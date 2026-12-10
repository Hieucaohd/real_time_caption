from __future__ import annotations

import json
import logging
import queue
import shutil
import threading
import uuid
from collections import deque
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from caption import chatgpt, chatgpt_dictation, livecaptions, paths, prompt_versions, vocab
from caption.conversations import ConversationStore, ConversationTranscript
from caption.settings import API_PROVIDERS, Settings
from caption.shared_access import ProcessLock, capture_lock
from caption.translation import Config, LIVE_PREVIEW_ENGINES, Translator, download_offline, validate_language_pair
from caption.translation_store import TranslationStore
from caption.translation_worker import TranslationWorker
from caption.translation_batch import SentenceBatcher
from caption.realtime_translation import RealtimePassage
from caption.google_capture import GoogleCapture
from caption.voca_client import VocaClient
from caption.transcript_export import last_lines
from . import llm

log = logging.getLogger(__name__)
CHATGPT_JOB_KINDS = {'chat', 'summary', 'vocab', 'research'}


class Service:
    def __init__(self):
        self.store = ConversationStore()
        self.translations = TranslationStore(self.store.db_path)
        self.translations.recover()
        self.worker = TranslationWorker(self.translations)
        from .translation_stream import TranslationUpdates
        self.translation_updates = TranslationUpdates()
        self.worker.on_google_update = self.translation_updates.publish
        self.lock = threading.RLock()
        self.reader = self.transcript = None
        self.capture = dict(active=False, conversation_id=None, partial='', status='Ready', error='', warning='')
        self.jobs = {}
        self.job_cancel = {}
        self.busy = False
        self.lan_job_active = False
        self.owner_jobs_waiting = deque()
        self.closed = False
        self.translation_preview = ''
        self.translation_issue = ''
        self.preview_revision = 0
        self.preview_timer = None
        self.preview_snapshot = None
        self.preview_context = None
        self.realtime_passage = RealtimePassage()
        self.google_capture = None
        self.caption_session_source = None
        self.google_timer = None
        self.last_final = ''
        self.final_revision = 0
        self.batcher = SentenceBatcher(self.schedule, lambda timer: timer.cancel(), self.submit_batch, self.translation_error)
        self.overlay_process = None
        self._stop = threading.Event()
        self._events = threading.Thread(target=self.drain, name='web-translation-events', daemon=True)
        self._events.start()
        from .research import Research
        self.research = Research(self)
        from .realtime_chat import RealtimeChat
        self.realtime_chat = RealtimeChat(self)
        from .realtime_popup import RealtimePopups
        self.realtime_popups = RealtimePopups(self)
        from caption.livecaptions_settings import PreferenceRestorer
        self.captions_preferences = PreferenceRestorer(self.store)
        self.captions_preferences.start()

    def schedule(self, ms, callback):
        def run():
            with self.lock:
                if not self.closed:
                    callback()
        timer = threading.Timer(ms / 1000, run)
        timer.daemon = True
        timer.start()
        return timer

    def conversation(self, cid):
        item = self.store.get(cid)
        if not item:
            raise KeyError('Conversation not found')
        return item

    def transcript_for(self, cid):
        return ConversationTranscript(self.conversation(cid), self.store)

    def translation_config(self, cid, settings=None):
        return Config.from_settings(settings or Settings.load(), self.translations.language_pair(cid))

    def save_translation_languages(self, cid, source, target):
        validate_language_pair(source, target)
        with self.lock:
            self.conversation(cid)
            settings = Settings.load()
            previous = self.translation_config(cid, settings)
            self.translations.save_languages(cid, source, target)
            if (source, target) == (previous.source, previous.target):
                return
            if previous.engine == 'google_web':
                self.worker.cancel_google(cid, previous)
            if self.capture['active'] and self.capture['conversation_id'] == cid:
                self.worker.resume()
                self.translation_issue = ''
                self.clear_preview()
                if settings.translation_enabled and previous.engine == 'google_web':
                    self.send_google(force=True)
                elif previous.engine in LIVE_PREVIEW_ENGINES:
                    self.update_preview(settings)
            self.translation_updates.publish(cid, self.translation_config(cid, settings))

    def state(self, *, include_popup_translation=False):
        with self.lock:
            settings = Settings.load()
            source = self.capture.get('source') if self.capture['active'] else (
                settings.web_capture_source if settings.chatgpt_allowed else 'windows')
            state = dict(capture={**self.capture, 'source': source,
                        'warning': self.capture['warning'] or (self.captions_preferences.warning if source == 'windows' else '')}, jobs=[dict(j) for j in self.jobs.values()],
                        translation_preview=self.translation_preview, translation_error=self.translation_issue,
                        last_final=self.last_final if source == self.caption_session_source else '',
                        final_revision=self.final_revision, overlay_visible=self.overlay_visible())
            if include_popup_translation:
                state['translation_enabled'] = settings.translation_enabled
                state['popup_translation'] = ''
                session = self.google_capture
                if (settings.overlay_show_translation and settings.translation_enabled and session
                        and source == self.caption_session_source):
                    cid = session.conversation_id
                    config = self.translation_config(cid, settings)
                    if config.engine in LIVE_PREVIEW_ENGINES and self.translation_preview:
                        state['popup_translation'] = self.translation_preview[-1600:]
                    else:
                        state['popup_translation'] = self.translations.popup_translation(
                            cid, config, session.key, session.anchor)
            return state

    def start(self, cid, return_tab=''):
        with self.lock:
            if self.reader:
                raise ValueError('Pause the active recording before starting another one.')
            self.clear_preview()
            settings = Settings.load()
            source = settings.web_capture_source if settings.chatgpt_allowed else 'windows'
            chatgpt_dictation.validate_source(source)
            transcript = self.transcript_for(cid)
            transcript.begin_segment(chatgpt_dictation.LABEL if source == 'chatgpt' else livecaptions.LABEL)
            try:
                self.translations.sync_transcript(transcript)
                prior = self.translations.lines(cid)
                if self.google_timer:
                    self.google_timer.cancel()
                    self.google_timer = None
                self.google_capture = GoogleCapture(cid, prior[-1]['origin'] if prior else '')
                if settings.translation_enabled and settings.translation_engine == 'google_web':
                    self.worker.resume()
                    self.translation_issue = ''
                self.store.set_status(cid, 'recording')
                self.transcript = transcript
                if self.capture['conversation_id'] != cid or self.caption_session_source != source:
                    self.last_final = ''
                self.caption_session_source = source
                self.capture = dict(active=True, conversation_id=cid, partial='', source=source,
                    status='Đang mở tab thu âm ChatGPT…' if source == 'chatgpt' else 'Connecting to Windows Live Captions…', error='', warning='')
                self.reader = (chatgpt_dictation.ChatGPTDictationReader(self.on_caption, return_tab)
                    if source == 'chatgpt' else livecaptions.LiveCaptionsReader(self.on_caption))
                self.reader.start()
            except Exception:
                transcript.close()
                self.reader = self.transcript = None
                self.capture['active'] = False
                raise
        return self.state()

    def pause(self):
        with self.lock:
            self.realtime_chat.stop()
            if self.reader:
                self.capture['status'] = 'Stopping…'
                self.reader.stop()
        return self.state()

    def on_caption(self, event):
        with self.lock:
            try:
                if event.kind in ('ready', 'status'):
                    self.capture['status'] = event.text
                elif event.kind == 'warning':
                    self.capture['warning'] = event.text
                elif event.kind in ('error', 'login_required'):
                    if event.kind == 'login_required':
                        self.mark_chatgpt_signed_out()
                    self.capture['error'] = event.text
                    self.capture['status'] = event.text
                    if self.reader:
                        self.reader.stop()
                elif event.kind == 'partial':
                    self.capture['partial'] = event.text
                    if self.google_capture:
                        self.google_capture.partial = event.text
                        self.queue_google()
                    self.update_preview(Settings.load())
                elif event.kind == 'final' and self.transcript:
                    if self.google_capture:
                        self.google_capture.final(event.text)
                        self.queue_google()
                    if self.preview_context:
                        self.realtime_passage.final(event.text)
                    self.last_final = event.text
                    self.final_revision += 1
                    self.on_lines(self.transcript.write(event.text, event.end_of_utterance))
                elif event.kind == 'stopped':
                    try:
                        self.clear_preview()
                        if self.transcript:
                            self.on_lines(self.transcript.close())
                        self.send_google()
                        self.batcher.flush()
                    finally:
                        self.capture.update(active=False, partial='', status=self.capture['error'] or 'Paused')
                        self.transcript = self.reader = None
            except Exception as exc:
                log.exception('Live Captions event failed')
                self.capture['error'] = str(exc)
                if self.reader:
                    self.reader.stop()
                return False
            return True

    def on_lines(self, captured):
        settings = Settings.load()
        google = settings.translation_enabled and settings.translation_engine == 'google_web'
        config = None
        for origin, stamp, text in captured:
            line = self.translations.line(self.capture['conversation_id'], origin, stamp, text)
            if settings.translation_enabled and not google:
                try:
                    if config is None:
                        config = self.translation_config(line['conversation_id'], settings)
                    if config.engine == 'ollama':
                        self.submit_batch([line], config)
                    else:
                        self.batcher.add(line, config, settings.translation_batch_size, settings.translation_batch_timeout)
                except Exception as exc:
                    self.translation_error(exc)
        if captured:
            self.realtime_chat.transcript_added(self.capture['conversation_id'])

    def queue_google(self):
        settings = Settings.load()
        if settings.translation_enabled and settings.translation_engine == 'google_web' and self.google_timer is None:
            self.google_timer = self.schedule(300, self.send_google)

    def send_google(self, force=False):
        if self.google_timer:
            self.google_timer.cancel()
            self.google_timer = None
        settings = Settings.load()
        session = self.google_capture
        if not session or settings.translation_engine != 'google_web' or not (force or settings.translation_enabled):
            return False
        try:
            return self.worker.sync_google(session.conversation_id, self.translation_config(session.conversation_id, settings), force=force,
                text=session.snapshot(), session_key=session.key, source_anchor=session.anchor)
        except Exception as exc:
            self.translation_error(exc)
            return False

    def clear_preview(self, reset_passage=True):
        """Cancel live work; persisted passages are never cleared by final jobs."""
        if reset_passage:
            self.realtime_passage = RealtimePassage()
        self.preview_revision += 1
        self.preview_snapshot = self.preview_context = None
        if self.preview_timer:
            self.preview_timer.cancel()
            self.preview_timer = None
        self.translation_preview = ''
        self.worker.cancel_preview()

    def update_preview(self, settings):
        text = self.capture['partial'].strip()
        if not (self.capture['active'] and self.transcript and settings.translation_enabled
                and settings.translation_partial and settings.translation_engine in LIVE_PREVIEW_ENGINES):
            self.clear_preview()
            return
        config = self.translation_config(self.capture['conversation_id'], settings)
        context = (self.capture['conversation_id'], config.fingerprint)
        if context != self.preview_context:
            self.clear_preview()
            self.preview_context = context
        if self.realtime_passage.advance(text):
            self.clear_preview(reset_passage=False)
            self.preview_context = context
        combined = self.realtime_passage.source(text)
        if not combined:
            return
        snapshot = (self.capture['conversation_id'], combined, config, self.preview_revision)
        if snapshot == self.preview_snapshot:
            return
        self.preview_snapshot = snapshot
        # Throttle rather than debounce: continuous speech must still be sent.
        # Keep the in-flight result; the worker coalesces pending drafts.
        if self.preview_timer is None:
            self.preview_timer = self.schedule(300, self.send_preview)

    def send_preview(self):
        self.preview_timer = None
        if self.preview_snapshot:
            settings = Settings.load()
            cid = self.capture['conversation_id']
            context = (cid, self.translation_config(cid, settings).fingerprint)
            if not (self.capture['active'] and settings.translation_enabled and settings.translation_partial
                    and settings.translation_engine in LIVE_PREVIEW_ENGINES and context == self.preview_context):
                self.clear_preview()
                return
            try:
                self.worker.preview(*self.preview_snapshot)
            except Exception as exc:
                self.translation_error(exc)

    def submit_batch(self, lines, config):
        try:
            self.worker.submit_batch(lines, config)
        except Exception as exc:
            self.translation_error(exc)

    def translation_error(self, exc):
        # Keep the original provider error, not a subsequent "worker paused".
        if not self.translation_issue:
            self.translation_issue = str(exc)

    def drain(self):
        while not self._stop.wait(.2):
            try:
                while True:
                    task, status, value = self.worker.results.get_nowait()
                    with self.lock:
                        current_preview = (task.revision == self.preview_revision
                            and task.line['conversation_id'] == self.capture['conversation_id']
                            and self.capture['active'])
                        if task.preview and current_preview and status == 'done':
                            try:
                                self.translations.save_realtime(task.line['conversation_id'], self.realtime_passage.key,
                                    task.config, task.line['source_text'], value)
                            except Exception as exc:
                                log.exception('Could not save realtime translation')
                                self.translation_error(exc)
                                continue
                            self.realtime_passage.rendered_source = task.line['source_text']
                            self.translation_preview = value
                            if not self.capture['partial'].strip():
                                self.update_preview(Settings.load())
                        if status in ('error', 'waiting') and (not task.preview or current_preview):
                            self.translation_issue = value
                        elif status == 'done' and (not task.preview or current_preview):
                            self.translation_issue = ''
            except queue.Empty:
                pass

    def translate(self, cid, ids=None, force=False):
        self.translations.sync_transcript(self.transcript_for(cid))
        settings = Settings.load()
        config = self.translation_config(cid, settings)
        config.validate()
        if config.engine == 'google_web':
            self.worker.resume()
            self.translation_issue = ''
            if self.google_capture and self.google_capture.conversation_id == cid:
                submitted = self.send_google(force=True)
                return {'batches': int(submitted), 'lines': int(bool(self.google_capture.text))}
            submitted = self.worker.sync_google(cid, config, force=force)
            return {'batches': int(submitted), 'lines': len(self.translations.lines(cid))}
        lines = self.translations.lines(cid) if ids else self.translations.missing(cid, config)
        if ids:
            lines = [line for line in lines if line['id'] in ids]
        count = 1 if config.engine == 'ollama' else max(1, int(settings.translation_batch_size))
        self.worker.resume()
        self.translation_issue = ''
        submitted = sum(bool(self.worker.submit_batch(lines[i:i+count], config, force=force)) for i in range(0, len(lines), count))
        return {'batches': submitted, 'lines': len(lines)}

    def llm_settings(self, cid, tab, settings=None):
        settings = settings if settings is not None else Settings.load()
        override = self.store.llm_tab_overrides(cid).get(tab)
        return settings.for_llm_target(override) if override else settings

    def create_job(self, cid, kind, payload, *, lan_guest=False, retry_vocab=None):
        with self.lock:
            if kind in CHATGPT_JOB_KINDS:
                settings = self.llm_settings(cid, kind)
                target = payload.get('_llm') or settings.llm_target()
                settings.require_llm(target)
                if payload.get('files'):
                    settings.require_llm_attachments()
                payload = {**payload, '_llm': target}
            if self.busy and (lan_guest or not (kind == 'vocab' or self.lan_job_active or self.owner_jobs_waiting)):
                raise ValueError('Wait for the current ChatGPT request, or cancel it first.')
            if len(self.owner_jobs_waiting) >= 20:
                if kind == 'vocab':
                    raise ValueError('Hàng đợi đã đầy. Hãy chờ yêu cầu hiện tại.')
                raise ValueError('Wait for the current ChatGPT request, or cancel it first.')
            conversation = self.conversation(cid)
            if (kind == 'voca-save' or (kind == 'vocab' and payload.get('save_voca'))) and '_voca_collection_id' not in payload:
                collection_id = conversation.voca_collection_id
                if collection_id is None:
                    collection_id = Settings.load().voca_collection_id
                payload = {**payload, '_voca_collection_id': collection_id}
            job = dict(id=uuid.uuid4().hex, conversation_id=cid, kind=kind, status='queued',
                       created_at=datetime.now().isoformat(timespec='seconds'),
                       detail='Preparing…', partial='', error='', result=None)
            if kind == 'vocab':
                words = vocab.parse_input(payload.get('message', ''))
                if not words or len(words) > 100:
                    raise ValueError('Enter between 1 and 100 words.')
                payload = {**payload, '_vocab_words': words}
                job.update(vocab_words=words, vocab_sentence=payload.get('vocab_sentence', '').strip())
                if retry_vocab:
                    job.update(id=retry_vocab['id'], created_at=retry_vocab['created_at'])
            if kind in CHATGPT_JOB_KINDS:
                job['llm_provider'] = target['provider']
            if lan_guest:
                job['lan_guest'] = True
            self.jobs[job['id']] = job
            self.job_cancel[job['id']] = threading.Event()
            if self.busy:
                job['detail'] = 'Đang chờ lượt trên máy chủ…'
                self.owner_jobs_waiting.append((job, dict(payload)))
            else:
                self._launch_job(job, dict(payload))
            return dict(job)

    def retry_vocab_job(self, jid):
        with self.lock:
            job = self.jobs[jid]
            if job['status'] not in ('error', 'cancelled'):
                raise ValueError('Only failed or cancelled requests can be retried.')
            return self.create_job(job['conversation_id'], 'vocab', job['_retry'], retry_vocab=job)

    def _launch_job(self, job, payload):
        self.busy = True
        self.lan_job_active = bool(job.get('lan_guest'))
        threading.Thread(target=self.run_job, args=(job, payload), daemon=True, name='web-chatgpt').start()

    def update_job(self, job, **values):
        with self.lock:
            job.update(values)

    def run_job(self, job, payload):
        cancel = self.job_cancel[job['id']]
        try:
            if cancel.is_set():
                raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
            with ProcessLock(paths.CACHE_DIR / 'web-job.lock'):
                self.update_job(job, status='working')
                settings = Settings.load()
                cid, kind = job['conversation_id'], job['kind']
                if kind == 'open-chatgpt':
                    from caption.chatgpt_navigation import open_response
                    Settings.load().require_chatgpt()
                    open_response(*payload['_response_source'])
                    result = None
                elif kind == 'translation-test':
                    result = Translator().translate('Hello, this is a translation test.', self.translation_config(cid, settings), cancel)
                elif kind == 'translation-download':
                    download_offline()
                    result = 'Offline model downloaded.'
                elif kind == 'voca-save':
                    result = self.save_vocab(payload['words'], settings, payload['_voca_collection_id'])
                    self.store.add_message(cid, 'bot', 'Vocabulary · saved to Voca', json.dumps(result, ensure_ascii=False), kind='vocab')
                else:
                    target = payload['_llm']
                    settings = settings.for_llm_target(target)
                    settings.require_llm(target)
                    prepared = payload.get('_prepared') or self.prepare_request(cid, kind, payload, settings)
                    payload['_prepared'] = prepared
                    if prepared['attachments']:
                        settings.require_llm_attachments()
                    if cancel.is_set():
                        raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
                    if prepared.get('create_new_tab'):
                        self.update_job(job, detail='Đang mở tab ChatGPT mới…')
                        tab = chatgpt.open_new_chatgpt_tab(return_tab=payload.get('_return_tab', ''))
                        # Keep this target for a manual retry; never navigate the
                        # previously selected tab or create another on every retry.
                        prepared.update(selected_tab=tab.key, new_chat=False, create_new_tab=False)
                        if cancel.is_set():
                            raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
                    response_tab = {}
                    response_source = {}
                    result = llm.ask(settings, target, prepared['prompt'], [Path(x) for x in prepared['attachments']],
                        lambda text: self.update_job(job, detail=text),
                        history=prepared.get('history', ()),
                        ollama_task=prepared.get('ollama_task', ''),
                        new_chat=prepared['new_chat'], tab_name=prepared['tab_name'],
                        selected_tab=prepared['selected_tab'], power=prepared['power'], cancel_event=cancel,
                        on_partial=lambda text: self.update_job(job, partial=text),
                        on_response_tab=lambda title: response_tab.update(title=title),
                        on_response_source=response_source.update)
                    if kind == 'vocab':
                        words = [vocab.NewWord(**w) for w in prepared['words']]
                        vocab.parse_answer(result, words)
                        result = [asdict(w) for w in words]
                        mid = self.store.add_message(cid, 'bot', 'Vocabulary', json.dumps(result, ensure_ascii=False), kind='vocab',
                                                     response_tab_title=response_tab.get('title', ''), **response_source)
                        self.update_job(job, answer_id=mid, result=result)
                        if payload.get('save_voca') and settings.voca_api_key:
                            result = self.save_vocab(result, settings, payload['_voca_collection_id'])
                            self.store.update_message_content(cid, mid, json.dumps(result, ensure_ascii=False))
                    else:
                        label = f"{API_PROVIDERS[target['provider']]} · {target['model']}" if target['provider'] in API_PROVIDERS else 'ChatGPT'
                        self.store.add_message(cid, 'bot', label, result, kind=kind,
                                               response_tab_title=response_tab.get('title', ''), **response_source)
                        if kind == 'summary':
                            with (self.conversation(cid).folder / 'summaries.md').open('a', encoding='utf-8') as stream:
                                stream.write(f'<!-- {label} summary, {datetime.now():%Y-%m-%d %H:%M:%S} -->\n\n{result}\n\n---\n\n')
                self.update_job(job, status='done', partial='', result=result, detail='Completed')
        except Exception as exc:
            log.exception('Web job failed')
            message = str(exc)
            if job['kind'] == 'chat' and isinstance(exc, chatgpt.ChatGPTCopyError) and not cancel.is_set():
                mid = self.store.add_message(job['conversation_id'], 'bot', 'ChatGPT', '',
                    response_tab_title=exc.title, **exc.source)
                self.update_job(job, answer_id=mid)
                message = 'ChatGPT chưa copy được nội dung. Bấm “Lấy lại câu trả lời” ở câu trả lời trống để đọc lại, không gửi lại câu hỏi.'
            if job['kind'] == 'chat' and not job.get('lan_guest') and isinstance(exc, chatgpt.ChatGPTTabClosed) and not cancel.is_set():
                if payload.get('_prepared', {}).get('new_tab_mode'):
                    payload['_prepared'].update(create_new_tab=True, selected_tab=None)
                    message = 'Tab ChatGPT mới đã đóng. Bấm Retry để mở tab mới và gửi lại câu hỏi.'
                else:
                    message = self.recover_chat_tab(job, payload)
            self.update_job(job, status='cancelled' if cancel.is_set() else 'error', error=message,
                            detail='Request stopped', _retry=payload)
            if isinstance(exc, chatgpt.ChatGPTLoginRequired):
                self.mark_chatgpt_signed_out()
        finally:
            with self.lock:
                self.busy = False
                self.lan_job_active = False
                # Handoff under the same lock so a guest cannot claim the slot first.
                if self.owner_jobs_waiting and not self.closed:
                    self._launch_job(*self.owner_jobs_waiting.popleft())

    def list_chatgpt_tabs(self):
        """Only ordinary tabs are selectable by Chat, Summary, and research."""
        Settings.load().require_chatgpt()
        tabs = chatgpt.list_chrome_chatgpt_tabs()
        reserved = self.realtime_chat.store.tab_keys()
        return [tab for tab in tabs if tab.key not in reserved
                and tab.key != chatgpt.VOCAB_TAB and not chatgpt.is_dictation_tab(tab.key)]

    def stop_chatgpt(self):
        with self.lock:
            settings = Settings.load()
            self.realtime_chat.stop_for_llm_change(settings, settings, {'chatgpt'})
            for jid, job in self.jobs.items():
                if (job.get('llm_provider') == 'chatgpt' and job['kind'] in CHATGPT_JOB_KINDS
                        and job['status'] in ('working', 'queued')):
                    self.job_cancel[jid].set()
            if self.capture['active'] and self.capture.get('source') == 'chatgpt':
                self.pause()

    def mark_chatgpt_signed_out(self):
        """An explicit login screen on the target tab overrides the saved claim."""
        with self.lock:
            settings = Settings.load()
            if not settings.chatgpt_allowed:
                return
            settings.chatgpt_login_status = 'signed_out'
            settings.web_capture_source = 'windows'
            settings.save()
            self.stop_chatgpt()

    def recover_chat_tab(self, job, payload):
        """Repair only the selection. The failed question requires manual Retry."""
        self.update_job(job, error_code='chatgpt_tab_closed')
        prepared = payload.get('_prepared', {})
        old_key = prepared.get('selected_tab') or payload.get('selected_tab', '')
        try:
            tabs = self.list_chatgpt_tabs()
            chosen = tabs[0] if tabs else None
            settings = Settings.load()
            settings.chatgpt_selected_tab = chosen.key if chosen else ''
            settings.chatgpt_selected_tab_title = chosen.title if chosen else ''
            settings.save()
            self.update_job(job, tab_recovery={
                'old_key': old_key, 'selected_tab': settings.chatgpt_selected_tab,
                'selected_tab_title': settings.chatgpt_selected_tab_title,
                'tabs': [asdict(tab) for tab in tabs],
            })
            # Retain the frozen prompt/uploads and change only the destination
            # for a later user-initiated Retry. Never create another job here.
            payload['selected_tab'] = settings.chatgpt_selected_tab
            prepared['selected_tab'] = settings.chatgpt_selected_tab
            if chosen:
                return (f'Tab ChatGPT cũ không được open, hiện tại đang chọn tab này: {chosen.title}. '
                        'Câu hỏi chưa được gửi lại. Bấm Retry nếu bạn muốn gửi lại.')
            return ('Tab ChatGPT cũ không còn mở và không tìm thấy tab ChatGPT nào đang mở. '
                    'Hãy mở hoặc chọn một tab rồi gửi lại câu hỏi. App chưa gửi lại câu hỏi.')
        except Exception as exc:
            log.exception('Could not refresh ChatGPT tabs after a missing selection')
            return f'Tab ChatGPT cũ không còn mở. Không quét lại được danh sách tab: {exc}. Câu hỏi chưa được gửi lại.'

    def prepare_request(self, cid, kind, payload, settings):
        transcript = self.transcript_for(cid)
        api_provider = settings.llm_provider in API_PROVIDERS
        lan_guest = bool(payload.get('_lan_guest'))
        if payload.get('files'):
            settings.require_llm_attachments()
        allow_files = settings.llm_attachments_allowed and not lan_guest
        attachments = []
        words = []
        history_messages = []
        ollama_task = ''
        selected_tab = payload.get('selected_tab') or (settings.summary_chatgpt_selected_tab if kind == 'summary' else settings.chatgpt_selected_tab)
        new_tab_mode = not api_provider and kind == 'chat' and payload.get('new_chat', settings.chat_new_chat)
        if lan_guest or new_tab_mode:
            selected_tab = None
        if kind == 'vocab':
            words = [vocab.NewWord(w) for w in payload['_vocab_words']]
            sentence = payload.get('vocab_sentence', '').strip()
            for word in words:
                if sentence:
                    word.sentence = sentence
                else:
                    word.sentence, word.time = vocab.find_context(transcript.path, word.word)
            prompt = vocab.build_prompt(words)
            selected_tab = None
            power = settings.vocab_chatgpt_power
        else:
            if not api_provider and not selected_tab and not new_tab_mode and not lan_guest:
                raise ValueError('Choose a ChatGPT Chrome tab first.')
            prompt_dir = prompt_versions.SUMMARY_DIR if kind == 'summary' else prompt_versions.CHAT_DIR
            version = prompt_versions.resolve(payload.get('prompt') or getattr(settings, f'{kind}_prompt'), prompt_dir)
            if not version:
                raise ValueError('No prompt version found.')
            upload = None
            attach = payload.get('attach_transcript', settings.summary_attach_transcript if kind == 'summary' else False)
            inline_transcript = ''
            if attach and (api_provider or lan_guest):
                inline_transcript = last_lines(transcript.read_text(), int(payload.get('max_lines', getattr(settings, f'{kind}_max_lines'))))
                if kind == 'summary' and not inline_transcript:
                    raise ValueError('This conversation has no saved captions yet.')
            elif attach and (allow_files or kind == 'summary'):
                if not transcript.has_text:
                    raise ValueError('This conversation has no saved captions yet.')
                original = transcript.snapshot(int(payload.get('max_lines', getattr(settings, f'{kind}_max_lines'))))
                if allow_files:
                    snapshot_dir = paths.CACHE_DIR / 'web-uploads' / uuid.uuid4().hex
                    snapshot_dir.mkdir(parents=True, exist_ok=True)
                    upload = snapshot_dir / original.name
                    shutil.copy2(original, upload)
                    attachments.append(upload)
                else:
                    upload = original
            prompt = chatgpt.build_prompt(upload, transcript.source, transcript.started,
                prompt_versions.path_for(version, prompt_dir), payload.get('message', '') if kind == 'chat' else '')
            ollama_task = prompt
            if upload and not allow_files:
                prompt += '\n\nDùng transcript dưới đây thay cho file transcript được nhắc đến trong prompt.\n\n' + upload.read_text(encoding='utf-8')
            if inline_transcript:
                prompt += '\n\nDùng transcript văn bản dưới đây.\n\n<transcript>\n' + inline_transcript + '\n</transcript>'
            if kind == 'chat':
                attach_history = payload.get('attach_history', settings.chat_attach_history)
                if api_provider and attach_history:
                    prior = self.store.chat_context_path(cid)
                    if prior and prior.is_file():
                        prompt += '\n\n<lich_su_chat>\n' + prior.read_text(encoding='utf-8') + '\n</lich_su_chat>'
                elif api_provider:
                    pairs, question = [], ''
                    prefix = API_PROVIDERS[settings.llm_provider] + ' · '
                    for item in self.store.messages(cid):
                        if item.kind != 'chat':
                            continue
                        if item.role == 'user':
                            question = item.content
                        elif item.role == 'bot':
                            if question and item.header.startswith(prefix) and item.content:
                                pairs.append((question, item.content))
                            question = ''
                    history_messages = llm.recent_messages(pairs)
                elif allow_files and attach_history:
                    history = self.store.chat_context_snapshot(cid)
                    if history:
                        attachments.append(history)
            for name in payload.get('files', []):
                attachments.append(self.file_path(cid, name))
            if allow_files and kind == 'chat' and payload.get('screenshot', settings.chat_screenshot) and not any(p.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp') for p in attachments):
                from .screen import capture
                shot = capture(self.conversation(cid).screenshots_dir)
                relative = shot.relative_to(self.conversation(cid).folder).as_posix()
                payload['files'] = [*payload.get('files', []), relative]
                attachments.append(shot)
            power = getattr(settings, f'{kind}_chatgpt_power')
        power = int(payload.get('power', power))
        if power not in (-1, 0, 1, 2):
            raise ValueError('Invalid ChatGPT power.')
        self.store.add_message(cid, 'user', 'Khách LAN' if lan_guest else 'You', payload.get('message') or 'Summarize this conversation',
            kind=kind, files=tuple(self.file_path(cid, name) for name in payload.get('files', [])))
        tab_name = chatgpt.VOCAB_TAB if kind == 'vocab' else f'{chatgpt.APP_TAB}-{cid}'
        if lan_guest:
            tab_name = f'{chatgpt.LAN_TAB_PREFIX}{cid}-{kind}'
        return dict(prompt=prompt, attachments=[str(p) for p in attachments], words=[asdict(w) for w in words], history=history_messages,
                    ollama_task=ollama_task,
                    selected_tab=selected_tab, power=None if power < 0 else power,
                    tab_name=tab_name,
                    create_new_tab=bool(new_tab_mode), new_tab_mode=bool(new_tab_mode),
                    new_chat=False if new_tab_mode else payload.get('new_chat', settings.summary_new_chat if kind == 'summary' else False))

    def file_path(self, cid, name):
        folder = self.conversation(cid).folder.resolve()
        path = (folder / name).resolve()
        if not path.is_relative_to(folder) or path == folder or not path.is_file():
            raise ValueError('Attachment not found in this conversation.')
        return path

    def save_vocab(self, words, settings, collection_id):
        if not settings.voca_api_key:
            raise ValueError('Enter your Voca API key in Settings.')
        values = [vocab.NewWord(**word) for word in words]
        kwargs = {'source': vocab.VOCA_SOURCE}
        if collection_id:
            kwargs['collection_id'] = collection_id
        report = VocaClient(api_key=settings.voca_api_key).add_words(vocab.voca_items(values, 'Real-time Caption'), **kwargs)
        for item in report['results']:
            word = values[item['index']]
            word.voca_status = item.get('status', '')
            word.voca_error = (item.get('error') or {}).get('message', '')
        return [asdict(w) for w in values]

    def close(self):
        self.realtime_popups.close()
        self.realtime_chat.close()
        self.captions_preferences.close()
        self.research.close()
        self.pause()
        reader = self.reader
        if reader:
            if hasattr(reader, 'shutdown'):
                reader.shutdown()
            reader._thread.join(timeout=6)
        with self.lock:
            self.closed = True
            self.batcher.clear()
            if self.preview_timer:
                self.preview_timer.cancel()
            if self.google_timer:
                self.google_timer.cancel()
            for cancel in self.job_cancel.values():
                cancel.set()
            self.worker.close()
            self._stop.set()
            self.hide_overlay()
        self.worker.join(timeout=2)

    def hide_overlay(self):
        if self.overlay_process and self.overlay_process.poll() is None:
            try:
                # EOF lets Tk shut down normally and persist the overlay position.
                if not self.overlay_process.stdin.closed:
                    self.overlay_process.stdin.close()
            except OSError:
                pass

    def overlay_visible(self):
        process = self.overlay_process
        return bool(process and process.poll() is None and process.stdin and not process.stdin.closed)
