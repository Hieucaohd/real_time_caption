from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Literal, get_type_hints
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field, create_model, ConfigDict

from caption import paths, prompt_versions, chatgpt, defaults
from caption.settings import (API_MODEL_CHOICES, API_PROVIDERS, CHATGPT_PLANS, CLOUDFLARE_ACCOUNT_ID,
                              LLM_TABS, Settings, llm_tab_override, ollama_base_url, validate_llm_model)
from caption.shared_access import BusyError, capture_lock
from caption.translation import ENGINES, LANGUAGES, TranslationError
from caption.translation_batch import batch_options
from caption.transcript_export import last_lines
from . import API_VERSION
from .service import Service
from .llm import model_catalog, ollama_models
from .server_math import browser_markdown
from .research_routes import router as research_router, preferences_router
from .response_source import ResponseSourceInput, chat_answer
from .livecaptions_routes import router as livecaptions_router
from .translation_stream import router as translation_stream_router
from .realtime_chat_routes import router as realtime_chat_router
from .realtime_prompt_routes import router as realtime_prompt_router
from .realtime_popup_routes import router as realtime_popup_router
from .lan_shares import LanShares
from .lan_interactions import DeviceApproval

ROOT = paths.BUNDLE_DIR
DIST = ROOT / 'web' / 'dist'
SettingsPatch = create_model('SettingsPatch', __config__=ConfigDict(extra='forbid', strict=True),
    web_theme=(Literal['light', 'dark'] | None, None),
    web_language=(Literal['vi', 'en'] | None, None),
    **{name: (kind | None, None) for name, kind in get_type_hints(Settings).items()
       if name not in ('web_language', 'chatgpt_login_status', 'openrouter_setup_complete',
                       'cloudflare_setup_complete', 'groq_setup_complete', 'ollama_setup_complete')})


class ChatGPTLoginCheck(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    chatgpt_plan: str | None = None
    select_provider: bool = False


def public_settings(settings, store):
    values = asdict(settings)
    for provider in API_PROVIDERS:
        key = f'{provider}_api_key'
        if key in values:
            values[f'{provider}_key_saved'] = bool(values.pop(key).strip())
    return {**values, 'llm_allowed': settings.llm_allowed, 'web_theme': store.web_theme(),
            'api_model_choices': API_MODEL_CHOICES}


def conversation_llm_settings(cid, store):
    settings = Settings.load()
    overrides = store.llm_tab_overrides(cid)
    scoped = {tab: settings.for_llm_target(overrides[tab]) if tab in overrides else settings for tab in LLM_TABS}
    return {'llm_tab_overrides': overrides,
            'llm_tab_targets': {tab: {**config.llm_target(), 'allowed': config.llm_allowed} for tab, config in scoped.items()}}


class ConversationInput(BaseModel):
    title: str = Field(default='New conversation', min_length=1, max_length=200)


class ConversationArchiveInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    archived: bool


class LanShareInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    host: str = Field(min_length=1, max_length=15)


LanShareMode = Literal['readonly', 'interactive']


class OllamaConnection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    base_url: str = Field(max_length=500)


class LLMTabInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: str = Field(max_length=32)
    model: str = Field(default='', max_length=200)


class VocaCollectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    collection_id: str | None = Field(max_length=256)


class RetryInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    selected_tab: str | None = Field(default=None, max_length=500)


class PromptInput(BaseModel):
    name: str = ''
    text: str = Field(min_length=1, max_length=200_000)
    overwrite: bool = False


class JobInput(BaseModel):
    kind: str = 'chat'
    message: str = Field(default='', max_length=100_000)
    vocab_sentence: str = Field(default='', max_length=2000)
    selected_tab: str = ''
    prompt: str = ''
    power: int | None = Field(default=None, ge=-1, le=2)
    max_lines: int | None = Field(default=None, ge=0, le=1_000_000)
    attach_transcript: bool | None = None
    attach_history: bool | None = None
    screenshot: bool | None = None
    new_chat: bool | None = None
    files: list[str] = Field(default_factory=list, max_length=20)
    words: list[dict] = Field(default_factory=list)  # VocaClient batches the saved vocabulary.
    save_voca: bool = False


class TranslateInput(BaseModel):
    ids: list[int] | None = None
    force: bool = False


class TranslationLanguages(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    source: str = Field(min_length=1, max_length=8)
    target: str = Field(min_length=1, max_length=8)


def create_app(service=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.service = service or Service()
        app.state.lan_shares = LanShares(app.state.service, DIST / 'share')
        try:
            app.state.lan_shares.resume()
            yield
        finally:
            app.state.lan_shares.close()
            app.state.service.close()

    app = FastAPI(title='Real-time Caption', lifespan=lifespan, docs_url=None, redoc_url=None)

    app.include_router(research_router)
    app.include_router(preferences_router)
    app.include_router(livecaptions_router)
    app.include_router(translation_stream_router)
    app.include_router(realtime_chat_router)
    app.include_router(realtime_prompt_router)
    app.include_router(realtime_popup_router)

    @app.middleware('http')
    async def local_only(request: Request, call_next):
        if request.url.hostname not in ('127.0.0.1', 'localhost', 'testserver'):
            return JSONResponse({'detail': 'Local access only'}, status_code=403)
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('origin')
            if request.headers.get('x-rtc-client') != 'web' or (origin and urlparse(origin).netloc != request.url.netloc):
                return JSONResponse({'detail': 'Open the app from its local URL.'}, status_code=403)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Cache-Control'] = 'no-store' if request.url.path.startswith('/api/') else 'no-cache'
        # Only the dedicated popup view can be embedded by our same-origin PiP.
        response.headers['X-Frame-Options'] = ('SAMEORIGIN' if request.url.path == '/' and request.query_params.get('realtime_popup') else 'DENY')
        return response

    @app.exception_handler(ValueError)
    @app.exception_handler(TranslationError)
    @app.exception_handler(chatgpt.ChatGPTError)
    async def invalid(_, exc):
        return JSONResponse({'detail': str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        if request.url.path == '/api/settings':
            # A rejected Settings payload can contain the user's API key.
            return JSONResponse({'detail': 'Dữ liệu cài đặt không hợp lệ.'}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(chatgpt.ChatGPTLoginRequired)
    async def login_required(request, exc):
        svc(request).mark_chatgpt_signed_out()
        return JSONResponse({'detail': str(exc)}, status_code=400)

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse({'detail': str(exc)}, status_code=404)

    @app.exception_handler(BusyError)
    async def busy(_, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.exception_handler(Exception)
    async def failure(_, exc):
        logging.getLogger(__name__).exception('Web request failed')
        return JSONResponse({'detail': 'Operation failed. See caption-web.log for details.'}, status_code=500)

    def svc(request):
        return request.app.state.service

    @app.get('/api/health')
    def health():
        return {'app': 'real-time-caption-web', 'data_dir': str(paths.DATA_DIR), 'version': API_VERSION}

    @app.get('/api/capture/state')
    def capture_state(request: Request):
        state = svc(request).state(include_popup_translation=True)
        return {key: state[key] for key in ('capture', 'last_final', 'final_revision', 'popup_translation', 'translation_enabled')}

    @app.get('/api/bootstrap')
    def bootstrap(request: Request):
        s = svc(request)
        state = s.state()
        state['jobs'] = [{k: v for k, v in job.items() if not k.startswith('_')} for job in state['jobs']]
        return {**state, 'api_version': API_VERSION, 'ui_defaults': defaults.get('web'),
                'conversations': [asdict(c) for c in s.store.list()],
                'settings': public_settings(Settings.load(), s.store), 'engines': ENGINES, 'languages': LANGUAGES,
                'prompts': {kind: prompt_versions.list_versions(folder) for kind, folder in
                            [('chat', prompt_versions.CHAT_DIR), ('summary', prompt_versions.SUMMARY_DIR)]}}

    @app.get('/api/conversations/{cid}')
    def detail(cid: str, request: Request):
        s = svc(request)
        transcript = s.transcript_for(cid)
        s.translations.sync_transcript(transcript)
        messages = []
        for message in s.store.messages(cid):
            value = asdict(message)
            # Browser math uses dollar delimiters; stored Markdown stays byte-for-byte intact.
            value['markdown'] = browser_markdown(message.content) if message.role == 'bot' else message.content
            if message.attachment:
                p = Path(message.attachment)
                if p.is_absolute():
                    try:
                        value['attachment'] = p.relative_to(transcript.folder).as_posix()
                    except ValueError:
                        value['attachment'] = None
            messages.append(value)
        config = s.translation_config(cid)
        lines = s.translations.lines(cid, config)
        return {'conversation': asdict(s.conversation(cid)), 'transcript': transcript.read_text(),
                'messages': messages, 'lines': lines, 'translation_languages': {'source': config.source, 'target': config.target},
                'translation_reading': s.translations.reading(cid, config, lines=lines),
                'realtime_activity': s.realtime_chat.store.recent_activity(cid),
                **conversation_llm_settings(cid, s.store)}

    @app.put('/api/conversations/{cid}/translation-languages')
    def save_translation_languages(cid: str, body: TranslationLanguages, request: Request):
        svc(request).save_translation_languages(cid, body.source, body.target)
        return body

    @app.put('/api/conversations/{cid}/answers/{mid}/source')
    def save_answer_source(cid: str, mid: int, body: ResponseSourceInput, request: Request):
        svc(request).conversation(cid)
        return svc(request).research.store.update_response_source(cid, body.model_dump(), mid=mid)

    @app.post('/api/conversations/{cid}/answers/{mid}/recopy')
    def recopy_answer(cid: str, mid: int, request: Request):
        from .recopy import refresh_answer
        return refresh_answer(svc(request), cid, mid=mid, return_tab=request.headers.get('X-RTC-Tab', ''))

    @app.post('/api/conversations/{cid}/answers/{mid}/open-chatgpt')
    def open_chatgpt_answer(cid: str, mid: int, request: Request):
        from caption.chatgpt_navigation import open_response
        Settings.load().require_chatgpt()
        with svc(request).store._connect() as db:
            answer = chat_answer(db, cid, mid)
        if answer['header'].split(' · ', 1)[0] != 'ChatGPT':
            raise ValueError('Câu trả lời này không đến từ tab ChatGPT.')
        url, position = answer['response_conversation_url'], answer['response_position']
        if not url or not position:
            raise ValueError('Cập nhật link và số thứ tự câu trả lời trong mục Nguồn ChatGPT.')
        return open_response(url, position)

    @app.post('/api/conversations')
    def create(body: ConversationInput, request: Request):
        from caption import livecaptions, chatgpt_dictation
        settings = Settings.load()
        label = chatgpt_dictation.LABEL if settings.web_capture_source == 'chatgpt' else livecaptions.LABEL
        service = svc(request)
        pair = settings.translation_source, settings.translation_target
        if pair[0] == pair[1] or any(code not in LANGUAGES for code in pair):
            pair = defaults.get('settings', 'translation_source'), defaults.get('settings', 'translation_target')

        def seed_settings(db, cid):
            service.realtime_chat.store.seed_settings(db, cid)
            service.translations.seed_languages(db, cid, pair)

        return asdict(service.store.create(label, body.title, initialize=seed_settings))

    @app.get('/api/conversations/{cid}/export')
    def export_conversation(cid: str, request: Request):
        from .conversation_archive import export_conversation as pack
        from caption.conversations import _safe_name
        service = svc(request)
        title = service.conversation(cid).title
        temporary = tempfile.TemporaryDirectory(prefix='rtc-export-')
        try:
            destination = Path(temporary.name) / 'conversation.zip'
            pack(service, cid, destination)
            return FileResponse(destination, media_type='application/zip',
                filename=_safe_name(title) + '.rtc-conversation.zip', background=BackgroundTask(temporary.cleanup))
        except Exception:
            temporary.cleanup()
            raise

    @app.post('/api/conversations/import')
    def import_conversation(request: Request, file: UploadFile):
        from .conversation_archive import import_conversation as unpack, MAX_ARCHIVE
        try:
            file.file.seek(0, 2)
            if file.file.tell() > MAX_ARCHIVE:
                raise ValueError('File import vượt giới hạn 512 MB.')
            file.file.seek(0)
            return asdict(unpack(svc(request), file.file))
        finally:
            file.file.close()

    @app.patch('/api/conversations/{cid}')
    def rename(cid: str, body: ConversationInput, request: Request):
        if svc(request).busy:
            raise ValueError('Wait for the current request before renaming.')
        return asdict(svc(request).store.rename(cid, body.title))

    @app.put('/api/conversations/{cid}/archive')
    def archive_conversation(cid: str, body: ConversationArchiveInput, request: Request):
        service = svc(request)
        with service.lock:
            return asdict(service.store.set_archived(cid, body.archived))

    @app.get('/api/conversations/{cid}/lan-share')
    def lan_share_status(cid: str, request: Request, mode: LanShareMode = 'readonly'):
        return request.app.state.lan_shares.status(cid, mode)

    @app.post('/api/conversations/{cid}/lan-share')
    def start_lan_share(cid: str, body: LanShareInput, request: Request, mode: LanShareMode = 'readonly'):
        return request.app.state.lan_shares.start(cid, body.host, mode)

    @app.delete('/api/conversations/{cid}/lan-share', status_code=204)
    def stop_lan_share(cid: str, request: Request, mode: LanShareMode = 'readonly'):
        request.app.state.lan_shares.stop(cid, mode)
        return Response(status_code=204)

    @app.get('/api/conversations/{cid}/lan-share/devices')
    def lan_share_devices(cid: str, request: Request):
        svc(request).conversation(cid)
        return request.app.state.lan_shares.interactions.owner_devices(cid)

    @app.put('/api/conversations/{cid}/lan-share/devices/{device}')
    def approve_lan_device(cid: str, device: str, body: DeviceApproval, request: Request):
        request.app.state.lan_shares.interactions.approve(cid, device, body.approved)
        return request.app.state.lan_shares.interactions.owner_devices(cid)

    @app.patch('/api/conversations/{cid}/voca-collection')
    def set_voca_collection(cid: str, body: VocaCollectionInput, request: Request):
        svc(request).store.set_voca_collection(cid, body.collection_id)
        return {'collection_id': body.collection_id}

    @app.post('/api/conversations/{cid}/capture')
    def start(cid: str, request: Request):
        return svc(request).start(cid, return_tab=request.headers.get('X-RTC-Tab', ''))

    @app.post('/api/capture/pause')
    def pause(request: Request):
        return svc(request).pause()

    @app.get('/api/conversations/{cid}/transcript')
    def transcript(cid: str, request: Request, count: int = 0):
        text = last_lines(svc(request).transcript_for(cid).read_text(), max(0, count))
        return Response(text, media_type='text/plain; charset=utf-8', headers={'Content-Disposition': 'attachment; filename="transcript.txt"'})

    @app.post('/api/conversations/{cid}/open-folder')
    def open_folder(cid: str, request: Request):
        os.startfile(svc(request).conversation(cid).folder)
        return {'ok': True}

    @app.get('/api/conversations/{cid}/files/{name:path}')
    def file(cid: str, name: str, request: Request):
        path = svc(request).file_path(cid, name)
        return FileResponse(path, filename=path.name)

    @app.post('/api/conversations/{cid}/files')
    async def upload(cid: str, request: Request, file: UploadFile, ai_tab: Literal['chat', 'research', 'summary', 'vocab', 'realtime'] = 'chat'):
        try:
            svc(request).llm_settings(cid, ai_tab).require_llm_attachments()
        except ValueError:
            await file.close()
            raise
        folder = svc(request).conversation(cid).folder / 'attachments'
        folder.mkdir(exist_ok=True)
        name = re.sub(r'[^\w. -]', '_', (file.filename or 'attachment').replace('\\', '/').split('/')[-1])[:100]
        path = folder / f'{uuid.uuid4().hex[:12]}_{name}'
        size = 0
        try:
            with path.open('xb') as stream:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > 50 * 1024 * 1024:
                        raise ValueError('Each attachment must be at most 50 MB.')
                    stream.write(chunk)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        finally:
            await file.close()
        return {'name': path.name, 'path': 'attachments/' + path.name, 'size': size}

    @app.post('/api/conversations/{cid}/screenshot')
    def screenshot(cid: str, request: Request, ai_tab: Literal['chat', 'research', 'summary', 'vocab', 'realtime'] = 'chat'):
        svc(request).llm_settings(cid, ai_tab).require_llm_attachments()
        from PIL import ImageGrab
        from caption.screenshot import save
        path = save(ImageGrab.grab(), svc(request).conversation(cid).screenshots_dir)
        return {'path': 'screenshots/' + path.name, 'name': path.name}

    @app.patch('/api/settings')
    def settings(body: SettingsPatch, request: Request):
        with svc(request).lock:
            return save_settings(body.model_dump(exclude_none=True), request)

    @app.put('/api/conversations/{cid}/llm-tabs/{tab}')
    def llm_tab_settings(cid: str, tab: str, body: LLMTabInput, request: Request):
        if tab not in LLM_TABS:
            raise ValueError('Cấu hình AI cho tab không hợp lệ.')
        override = llm_tab_override(body.provider, body.model) if body.provider else None
        service = svc(request)
        realtime = service.realtime_chat
        with service.lock, realtime.lock:
            service.conversation(cid)
            if tab == 'realtime' and realtime.settings_locked(cid):
                raise BusyError('Bấm Stop và chờ Chat realtime dừng trước khi đổi cấu hình AI.')
            before = service.llm_settings(cid, tab).llm_target() if tab == 'realtime' else None
            service.store.save_llm_tab(cid, tab, override)
            if before is not None:
                after = service.llm_settings(cid, tab).llm_target()
                if before != after:
                    realtime.prepare_target(cid, after, setting_changed=True)
            return conversation_llm_settings(cid, service.store)

    def save_settings(values, request):
        current = Settings.load()
        previous = replace(current)
        credential_changes = set()
        previous_google_model = current.translation_google_web_model
        if 'chatgpt_plan' in values and values['chatgpt_plan'] not in CHATGPT_PLANS:
            raise ValueError('Gói ChatGPT không hợp lệ.')
        capture_keys = {'web_capture_source'}
        if svc(request).capture['active'] and any(key in values and values[key] != getattr(current, key) for key in capture_keys):
            raise ValueError('Bấm Pause và chờ chốt transcript trước khi đổi nguồn.')
        theme = values.pop('web_theme', None)
        if 'ollama_base_url' in values:
            values['ollama_base_url'] = ollama_base_url(values['ollama_base_url'])
            if values['ollama_base_url'] != current.ollama_base_url:
                credential_changes.add('ollama')
        for provider, label in API_PROVIDERS.items():
            field = f'{provider}_api_key'
            if field in values:
                key = values[field].strip()
                if len(key) > 512 or any(not '!' <= char <= '~' for char in key):
                    raise ValueError(f'{label} API key không hợp lệ.')
                values[field] = key
                if key != getattr(current, field):
                    credential_changes.add(provider)
        if 'cloudflare_account_id' in values:
            account_id = values['cloudflare_account_id'].strip()
            if account_id and not CLOUDFLARE_ACCOUNT_ID.fullmatch(account_id):
                raise ValueError('Cloudflare Account ID phải gồm 32 ký tự thập lục phân.')
            values['cloudflare_account_id'] = account_id
            if account_id != current.cloudflare_account_id:
                credential_changes.add('cloudflare')
        for provider in API_PROVIDERS:
            field = f'{provider}_model'
            if field in values:
                values[field] = validate_llm_model(provider, values[field])
        for key, value in values.items():
            if key.endswith('_max_lines') and not 0 <= value <= 1_000_000:
                raise ValueError('Line count must be between 0 and 1000000.')
            if key.endswith('_power') and value not in (-1, 0, 1, 2):
                raise ValueError('Invalid ChatGPT power.')
            setattr(current, key, value)
        batch_options(current.translation_batch_size, current.translation_batch_timeout)
        from caption.chatgpt_dictation import validate_source
        validate_source(current.web_capture_source)
        if not current.chatgpt_allowed:
            if values.get('web_capture_source') == 'chatgpt':
                current.require_chatgpt()
            if 'chatgpt_login_status' in values:
                current.web_capture_source = 'windows'
        if current.translation_engine not in ENGINES:
            raise ValueError('Invalid translation engine.')
        if current.llm_provider not in ('chatgpt', *API_PROVIDERS):
            raise ValueError('Nhà cung cấp LLM không hợp lệ.')
        if current.translation_google_web_model not in ('', 'classic', 'advanced'):
            raise ValueError('Chọn mô hình Google Translate hợp lệ.')
        prompt = current.translation_ollama_prompt
        if len(prompt) > 4000 or not all(key in prompt for key in ('{source}', '{target}')):
            raise ValueError('Prompt dịch Ollama cần có {source} và {target}, tối đa 4.000 ký tự.')
        if current.translation_view not in ('history', 'parallel'):
            raise ValueError('Invalid translation view.')
        if not 8 <= current.overlay_font_size <= 96 or not 1 <= current.overlay_lines <= 10 or not .1 <= current.overlay_alpha <= 1:
            raise ValueError('Invalid overlay settings.')
        if values.get('llm_provider') in API_PROVIDERS:
            setattr(current, f'{current.llm_provider}_setup_complete', True)
        current.save()
        svc(request).realtime_chat.stop_for_llm_change(previous, current, credential_changes)
        if 'chatgpt_login_status' in values and not current.chatgpt_allowed:
            svc(request).stop_chatgpt()
        if 'web_capture_source' in values and not svc(request).capture['active']:
            if svc(request).capture.get('source') != current.web_capture_source:
                svc(request).last_final = ''
            svc(request).capture.update(source=current.web_capture_source, status='Ready', error='', warning='')
        if (values.keys() & {'translation_enabled', 'translation_partial', 'translation_engine',
                            'translation_source', 'translation_target'} or current.translation_engine == 'ollama'
                and values.keys() & {'ollama_base_url', 'ollama_model', 'translation_ollama_prompt'}):
            s = svc(request)
            with s.lock:
                s.clear_preview()
                s.update_preview(current)
        if theme is not None:
            svc(request).store.save_web_theme(theme)
        if values.get('translation_enabled'):
            svc(request).worker.resume()
            svc(request).translation_issue = ''
        if current.translation_engine == 'google_web' and current.translation_google_web_model != previous_google_model:
            s = svc(request)
            s.worker.resume()
            s.translation_issue = ''
            if s.capture['active'] and current.translation_enabled:
                s.send_google(force=True)
        saved = Settings.load()
        checked_fields = {'llm_provider', 'cloudflare_account_id', 'ollama_base_url',
                          *(f'{provider}_{field}' for provider in API_PROVIDERS for field in ('api_key', 'model'))} & values.keys()
        if 'llm_provider' in values and current.llm_provider in API_PROVIDERS:
            checked_fields.add(f'{current.llm_provider}_setup_complete')
        if any(getattr(saved, field) != getattr(current, field) for field in checked_fields):
            raise ValueError('Không lưu được cấu hình hỏi đáp vào cài đặt cục bộ. Hãy thử lại.')
        return public_settings(saved, svc(request).store)

    @app.get('/api/openrouter/models')
    def openrouter_models():
        return model_catalog()

    @app.post('/api/ollama/models')
    def list_ollama_models(body: OllamaConnection):
        return ollama_models(body.base_url)

    @app.get('/api/chrome-tabs')
    def tabs(request: Request):
        return [asdict(tab) for tab in svc(request).list_chatgpt_tabs()]

    @app.post('/api/chatgpt/login-status')
    def check_chatgpt_login(body: ChatGPTLoginCheck, request: Request):
        plan = body.chatgpt_plan
        if plan is not None and (not plan or plan not in CHATGPT_PLANS):
            raise ValueError('Gói ChatGPT không hợp lệ.')
        try:
            chatgpt.require_browser_login()
        except chatgpt.ChatGPTLoginRequired as exc:
            status, detail = 'signed_out', str(exc)
        except (chatgpt.ChatGPTLoginUnverified, chatgpt.ChatGPTVerificationRequired) as exc:
            status, detail = 'unknown', str(exc)
        else:
            status, detail = 'signed_in', 'Đã xác nhận đăng nhập trên tab ChatGPT.'
        values = {'chatgpt_login_status': status}
        if plan is not None:
            values['chatgpt_plan'] = plan
        if body.select_provider:
            values['llm_provider'] = 'chatgpt'
        with svc(request).lock:
            settings = save_settings(values, request)
        return {'status': status, 'detail': detail, 'settings': settings}

    @app.post('/api/chrome-tabs')
    def open_chatgpt_tab(request: Request):
        Settings.load().require_chatgpt()
        return asdict(chatgpt.open_new_chatgpt_tab(return_tab=request.headers.get('x-rtc-tab', '')))

    def prompt_dir(kind):
        if kind not in ('chat', 'summary'):
            raise ValueError('Unknown prompt type.')
        return prompt_versions.CHAT_DIR if kind == 'chat' else prompt_versions.SUMMARY_DIR

    @app.get('/api/prompts/{kind}')
    def prompt(kind: str, name: str = ''):
        folder = prompt_dir(kind)
        chosen = prompt_versions.resolve(name, folder)
        return {'name': chosen, 'text': prompt_versions.read(chosen, folder) if chosen else ''}

    @app.post('/api/prompts/{kind}')
    def save_prompt(kind: str, body: PromptInput):
        folder = prompt_dir(kind)
        if body.overwrite:
            if body.name not in prompt_versions.list_versions(folder):
                raise ValueError('Unknown prompt version.')
            name = prompt_versions.update_version(body.name, body.text, folder)
        else:
            name = prompt_versions.save_new_version(body.text, body.name, folder)
        return {'name': name}

    @app.post('/api/conversations/{cid}/jobs')
    def job(cid: str, body: JobInput, request: Request):
        if body.kind not in ('chat', 'summary', 'vocab', 'voca-save', 'translation-test', 'translation-download'):
            raise ValueError('Unknown task.')
        payload = body.model_dump(exclude_none=True)
        payload['_return_tab'] = request.headers.get('x-rtc-tab', '')
        return svc(request).create_job(cid, body.kind, payload)

    @app.post('/api/jobs/{jid}/cancel')
    def cancel(jid: str, request: Request):
        s = svc(request)
        job = s.jobs[jid]
        if job['kind'] == 'research':
            return s.research.cancel(job['conversation_id'], job['node_id'])
        s.job_cancel[jid].set()
        return {'ok': True}

    @app.post('/api/jobs/{jid}/retry')
    def retry(jid: str, request: Request, body: RetryInput | None = None):
        s = svc(request)
        job = s.jobs[jid]
        if job['kind'] == 'research':
            return s.research.retry(job['conversation_id'], job['node_id'])
        if job['kind'] == 'vocab' and not job.get('lan_guest'):
            return s.retry_vocab_job(jid)
        if job['status'] not in ('error', 'cancelled'):
            raise ValueError('Only failed or cancelled requests can be retried.')
        payload = job['_retry']
        if job['kind'] == 'chat' and job.get('error_code') == 'chatgpt_tab_closed':
            selected = body.selected_tab if body and body.selected_tab is not None else Settings.load().chatgpt_selected_tab
            if not selected:
                raise ValueError('Hãy mở hoặc chọn một tab ChatGPT trước khi gửi lại câu hỏi.')
            payload = {**payload, 'selected_tab': selected,
                       '_prepared': {**payload['_prepared'], 'selected_tab': selected}}
        return s.create_job(job['conversation_id'], job['kind'], payload)

    @app.post('/api/conversations/{cid}/translate')
    def translate(cid: str, body: TranslateInput, request: Request):
        return svc(request).translate(cid, body.ids, body.force)

    @app.post('/api/translation/stop')
    def stop_translation(request: Request):
        s = svc(request)
        with s.lock:
            s.batcher.clear()
            if s.google_timer:
                s.google_timer.cancel()
                s.google_timer = None
            s.worker.cancel_all()
            s.clear_preview()
        settings = Settings.load()
        settings.translation_enabled = False
        settings.save()
        return {'ok': True}

    @app.get('/api/translation/{line_id}/history')
    def translation_history(line_id: int, request: Request):
        return svc(request).translations.history(line_id)

    @app.get('/api/voca/collections')
    def collections():
        from caption.voca_client import VocaClient, VocaError
        key = Settings.load().voca_api_key
        if not key:
            raise ValueError('Thêm Voca API key trong Settings để tải collection.')
        try:
            return VocaClient(api_key=key, timeout=10, max_retries=1).collections()
        except VocaError as err:
            raise ValueError(f'Voca: {err}') from err

    @app.get('/api/conversations/{cid}/answers/{mid}/export')
    def export(cid: str, mid: int, request: Request, format: str = 'md'):
        message = next((m for m in svc(request).store.messages(cid) if m.id == mid and m.role == 'bot'), None)
        if not message:
            raise KeyError('Answer not found')
        if format not in ('md', 'docx', 'pdf'):
            raise ValueError('Choose Markdown, Word or PDF.')
        content = message.content
        rendered = False
        if message.kind == 'vocab':
            from caption.vocab import NewWord, card_html
            words = [NewWord(**word) for word in json.loads(content)]
            if format == 'md':
                content = '\n\n'.join(f'## {w.word}\n\n{w.phonetic} · {w.part_of_speech}\n\n{w.translation}\n\n{w.meaning}\n\n> {w.sentence}\n\n{w.context_translation}' for w in words)
            else:
                content = ''.join(card_html(word) for word in words)
                rendered = True
        if format == 'md':
            return Response(content, media_type='text/markdown', headers={'Content-Disposition': 'attachment; filename="answer.md"'})
        from caption.answer_export import export_html, prepare_html
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / f'answer.{format}'
            export_html(prepare_html(content, rendered=rendered), destination)
            return Response(destination.read_bytes(), media_type='application/octet-stream',
                            headers={'Content-Disposition': f'attachment; filename="answer.{format}"'})

    @app.post('/api/overlay')
    def overlay(request: Request):
        s = svc(request)
        with s.lock:
            if s.overlay_visible():
                s.hide_overlay()
                return {'visible': False}
            if s.overlay_process and s.overlay_process.poll() is None:
                try:
                    s.overlay_process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    raise ValueError('Popup đang đóng. Vui lòng bấm lại sau một giây.') from None
            command = ([sys.executable, '--overlay', str(request.base_url), '--overlay-parent', str(os.getpid())]
                       if paths.FROZEN else [sys.executable, '-m', 'web_api.overlay', str(request.base_url)])
            s.overlay_process = subprocess.Popen(command,
                                                cwd=paths.DATA_DIR if paths.FROZEN else ROOT, stdin=subprocess.PIPE,
                                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return {'visible': True}

    if (DIST / 'assets').is_dir():
        app.mount('/assets', StaticFiles(directory=DIST / 'assets'), name='assets')

    @app.get('/')
    def index():
        if not (DIST / 'index.html').is_file():
            return Response('Run setup_web.bat to build the React app.', status_code=503)
        return FileResponse(DIST / 'index.html')

    return app
