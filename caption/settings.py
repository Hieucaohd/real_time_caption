"""User preferences persisted to ``settings.json`` next to the app."""

from __future__ import annotations

import json
import logging
import os
import re
from urllib.parse import urlsplit
import tempfile
from dataclasses import asdict, dataclass, field, fields, replace

from . import defaults
from .paths import SETTINGS_PATH
from .shared_access import ProcessLock

log = logging.getLogger(__name__)
CHATGPT_PLANS = ('', 'free', 'go', 'plus', 'pro', 'business', 'enterprise', 'edu', 'other')
CHATGPT_LOGIN_STATUSES = ('', 'signed_in', 'signed_out')
CHATGPT_ATTACHMENTS_DISABLED = 'App đã tắt đính kèm file, ảnh và chụp màn hình cho ChatGPT Free. Đổi gói trong Settings để bật lại.'
CHATGPT_SIGNED_OUT = 'Các thao tác ChatGPT đang tắt. Sau khi đăng nhập trên Chrome, hãy bấm “Kiểm tra trên Chrome” trong Settings.'
DEFAULT_OPENROUTER_MODEL = 'nvidia/nemotron-3-ultra-550b-a55b:free'
DEFAULT_CLOUDFLARE_MODEL = '@cf/google/gemma-4-26b-a4b-it'
DEFAULT_GROQ_MODEL = 'openai/gpt-oss-20b'
DEFAULT_OLLAMA_MODEL = 'qwen3.5:4b-q4_K_M'
OLLAMA_MODEL_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}$'
API_PROVIDERS = {'openrouter': 'OpenRouter', 'cloudflare': 'Cloudflare Workers AI', 'groq': 'Groq Cloud',
                 'ollama': 'Ollama LAN'}
LLM_TABS = ('chat', 'research', 'summary', 'vocab', 'realtime')
# Models with documented text Chat Completions and streaming support.
API_MODEL_CHOICES = {
    'cloudflare': {
        DEFAULT_CLOUDFLARE_MODEL: 'Gemma 4 26B A4B',
        '@cf/openai/gpt-oss-20b': 'GPT-OSS 20B',
        '@cf/openai/gpt-oss-120b': 'GPT-OSS 120B',
        '@cf/qwen/qwen3.8-27b': 'Qwen 3.8 27B',
    },
    'groq': {
        DEFAULT_GROQ_MODEL: 'GPT-OSS 20B',
        'openai/gpt-oss-120b': 'GPT-OSS 120B',
        'qwen/qwen3.8-27b': 'Qwen 3.8 27B (Preview)',
    },
}
CLOUDFLARE_ACCOUNT_ID = re.compile(r'[0-9a-fA-F]{32}')


def validate_llm_model(provider, model):
    model = model.strip()
    if provider == 'openrouter' and (len(model) > 200 or not re.fullmatch(r'[\w.-]+/[\w./:+-]+', model, re.ASCII)):
        raise ValueError('Nhập ID mô hình OpenRouter hợp lệ.')
    if provider == 'ollama' and not re.fullmatch(OLLAMA_MODEL_PATTERN, model):
        raise ValueError('Nhập tên model Ollama hợp lệ, gồm cả tag nếu có.')
    if provider in API_MODEL_CHOICES and model not in API_MODEL_CHOICES[provider]:
        raise ValueError(f'Chọn một mô hình {API_PROVIDERS[provider]} trong danh sách.')
    return model


def llm_tab_override(provider, model=''):
    if provider not in ('chatgpt', *API_PROVIDERS):
        raise ValueError('Nhà cung cấp LLM không hợp lệ.')
    model = model.strip() if provider in API_PROVIDERS else ''
    return {'provider': provider, 'model': validate_llm_model(provider, model) if model else ''}


def ollama_base_url(value):
    value = value.strip()
    if not value:
        return ''
    try:
        url = urlsplit(value)
        port = url.port
        if (len(value) <= 500 and not any(c.isspace() or ord(c) < 32 or c == '\\' for c in value)
                and url.scheme in ('http', 'https') and url.hostname and port != 0
                and url.username is None and '?' not in value and '#' not in value
                and url.path.rstrip('/') in ('', '/v1')):
            return f'{url.scheme}://{url.netloc}/v1'
    except ValueError:
        pass
    raise ValueError('Nhập Base URL Ollama LAN dạng http://địa-chỉ:11434 hoặc http://địa-chỉ:11434/v1.')


@dataclass
class Settings:
    llm_provider: str = field(default_factory=lambda: defaults.get('settings', 'llm_provider'))
    llm_tab_overrides: dict = field(default_factory=lambda: defaults.get('settings', 'llm_tab_overrides'))
    openrouter_model: str = field(default_factory=lambda: defaults.get('settings', 'openrouter_model'))
    openrouter_api_key: str = field(default='', repr=False)
    openrouter_setup_complete: bool = False
    cloudflare_model: str = field(default_factory=lambda: defaults.get('settings', 'cloudflare_model'))
    cloudflare_account_id: str = field(default_factory=lambda: defaults.get('settings', 'cloudflare_account_id'))
    cloudflare_api_key: str = field(default='', repr=False)
    cloudflare_setup_complete: bool = False
    groq_model: str = field(default_factory=lambda: defaults.get('settings', 'groq_model'))
    groq_api_key: str = field(default='', repr=False)
    groq_setup_complete: bool = False
    ollama_base_url: str = field(default_factory=lambda: defaults.get('settings', 'ollama_base_url'))
    ollama_model: str = field(default_factory=lambda: defaults.get('settings', 'ollama_model'))
    ollama_setup_complete: bool = False
    chatgpt_plan: str = field(default_factory=lambda: defaults.get('settings', 'chatgpt_plan'))
    chatgpt_login_status: str = ''  # Device state, independent of build defaults.
    web_capture_source: str = field(default_factory=lambda: defaults.get("settings", "web_capture_source"))
    device_label: str = field(default_factory=lambda: defaults.get("settings", "device_label"))
    model: str = field(default_factory=lambda: defaults.get("settings", "model"))
    compute: str = field(default_factory=lambda: defaults.get("settings", "compute"))
    always_on_top: bool = field(default_factory=lambda: defaults.get("settings", "always_on_top"))
    show_overlay: bool = field(default_factory=lambda: defaults.get("settings", "show_overlay"))
    overlay_font_size: int = field(default_factory=lambda: defaults.get("settings", "overlay_font_size"))
    overlay_lines: int = field(default_factory=lambda: defaults.get("settings", "overlay_lines"))
    overlay_alpha: float = field(default_factory=lambda: defaults.get("settings", "overlay_alpha"))
    overlay_transparent: bool = field(default_factory=lambda: defaults.get("settings", "overlay_transparent"))
    overlay_click_through: bool = field(default_factory=lambda: defaults.get("settings", "overlay_click_through"))
    overlay_show_translation: bool = field(default_factory=lambda: defaults.get("settings", "overlay_show_translation"))
    summary_new_chat: bool = field(default_factory=lambda: defaults.get("settings", "summary_new_chat"))
    summary_attach_transcript: bool = field(default_factory=lambda: defaults.get("settings", "summary_attach_transcript"))
    summary_max_lines: int = field(default_factory=lambda: defaults.get("settings", "summary_max_lines"))
    chat_max_lines: int = field(default_factory=lambda: defaults.get("settings", "chat_max_lines"))
    transcript_export_max_lines: int = field(default_factory=lambda: defaults.get('settings', 'transcript_export_max_lines'))
    summary_prompt: str = field(default_factory=lambda: defaults.get("settings", "summary_prompt"))
    chat_prompt: str = field(default_factory=lambda: defaults.get("settings", "chat_prompt"))
    summary_chatgpt_power: int = field(default_factory=lambda: defaults.get("settings", "summary_chatgpt_power"))
    chat_chatgpt_power: int = field(default_factory=lambda: defaults.get("settings", "chat_chatgpt_power"))
    vocab_chatgpt_power: int = field(default_factory=lambda: defaults.get("settings", "vocab_chatgpt_power"))
    vocab_new_chat: bool = field(default_factory=lambda: defaults.get("settings", "vocab_new_chat"))
    vocab_save_voca: bool = field(default_factory=lambda: defaults.get("settings", "vocab_save_voca"))
    chat_attach_history: bool = field(default_factory=lambda: defaults.get("settings", "chat_attach_history"))
    chat_attach_transcript: bool = field(default_factory=lambda: defaults.get("settings", "chat_attach_transcript"))
    chat_new_chat: bool = field(default_factory=lambda: defaults.get("settings", "chat_new_chat"))
    chatgpt_selected_tab: str = field(default_factory=lambda: defaults.get("settings", "chatgpt_selected_tab"))
    chatgpt_selected_tab_title: str = field(default_factory=lambda: defaults.get("settings", "chatgpt_selected_tab_title"))
    summary_chatgpt_selected_tab: str = field(default_factory=lambda: defaults.get("settings", "summary_chatgpt_selected_tab"))
    chat_screenshot: bool = field(default_factory=lambda: defaults.get("settings", "chat_screenshot"))
    research_selected_tab: str = field(default_factory=lambda: defaults.get("settings", "research_selected_tab"))
    research_power: int = field(default_factory=lambda: defaults.get("settings", "research_power"))
    research_attach_transcript: bool = field(default_factory=lambda: defaults.get("settings", "research_attach_transcript"))
    research_max_lines: int = field(default_factory=lambda: defaults.get("settings", "research_max_lines"))
    research_screenshot: bool = field(default_factory=lambda: defaults.get("settings", "research_screenshot"))
    research_instructions: str = field(default_factory=lambda: defaults.get("settings", "research_instructions"))
    voca_api_key: str = field(default_factory=lambda: defaults.get("settings", "voca_api_key"))
    voca_collection_id: str = field(default_factory=lambda: defaults.get("settings", "voca_collection_id"))
    overlay_width: int = field(default_factory=lambda: defaults.get("settings", "overlay_width"))
    overlay_x: int = field(default_factory=lambda: defaults.get("settings", "overlay_x"))
    overlay_y: int = field(default_factory=lambda: defaults.get("settings", "overlay_y"))
    translation_engine: str = field(default_factory=lambda: defaults.get("settings", "translation_engine"))
    translation_google_web_model: str = field(default_factory=lambda: defaults.get("settings", "translation_google_web_model"))
    translation_ollama_prompt: str = field(default_factory=lambda: defaults.get('settings', 'translation_ollama_prompt'))
    translation_enabled: bool = field(default_factory=lambda: defaults.get("settings", "translation_enabled"))
    translation_partial: bool = field(default_factory=lambda: defaults.get("settings", "translation_partial"))
    translation_auto_scroll: bool = field(default_factory=lambda: defaults.get("settings", "translation_auto_scroll"))
    translation_view: str = field(default_factory=lambda: defaults.get("settings", "translation_view"))
    translation_batch_size: int = field(default_factory=lambda: defaults.get("settings", "translation_batch_size"))
    translation_batch_timeout: float = field(default_factory=lambda: defaults.get("settings", "translation_batch_timeout"))
    translation_source: str = field(default_factory=lambda: defaults.get("settings", "translation_source"))
    translation_target: str = field(default_factory=lambda: defaults.get("settings", "translation_target"))
    translation_azure_key: str = field(default_factory=lambda: defaults.get("settings", "translation_azure_key"))
    translation_azure_region: str = field(default_factory=lambda: defaults.get("settings", "translation_azure_region"))
    translation_google_key: str = field(default_factory=lambda: defaults.get("settings", "translation_google_key"))
    translation_gemini_key: str = field(default_factory=lambda: defaults.get("settings", "translation_gemini_key"))
    translation_gemini_model: str = field(default_factory=lambda: defaults.get("settings", "translation_gemini_model"))
    translation_gemini_prompt: str = field(default_factory=lambda: defaults.get("settings", "translation_gemini_prompt"))
    translation_device: str = field(default_factory=lambda: defaults.get("settings", "translation_device"))

    @property
    def chatgpt_allowed(self) -> bool:
        return self.chatgpt_login_status == 'signed_in'

    def require_chatgpt(self) -> None:
        if not self.chatgpt_allowed:
            raise ValueError(CHATGPT_SIGNED_OUT)

    @property
    def chatgpt_attachments_allowed(self) -> bool:
        return self.chatgpt_allowed and self.chatgpt_plan != 'free'

    def require_chatgpt_attachments(self) -> None:
        self.require_chatgpt()
        if not self.chatgpt_attachments_allowed:
            raise ValueError(CHATGPT_ATTACHMENTS_DISABLED)

    @property
    def llm_allowed(self) -> bool:
        if self.llm_provider not in API_PROVIDERS:
            return self.chatgpt_allowed
        if self.llm_provider == 'ollama':
            return bool(self.ollama_base_url and self.ollama_model)
        if self.llm_provider == 'cloudflare' and not CLOUDFLARE_ACCOUNT_ID.fullmatch(self.cloudflare_account_id):
            return False
        return bool(getattr(self, f'{self.llm_provider}_api_key').strip())

    @property
    def llm_attachments_allowed(self) -> bool:
        return self.llm_provider == 'chatgpt' and self.chatgpt_attachments_allowed

    def llm_target(self) -> dict:
        model = getattr(self, f'{self.llm_provider}_model') if self.llm_provider in API_PROVIDERS else ''
        return {'provider': self.llm_provider, 'model': model}

    def for_llm_tab(self, tab):
        override = self.llm_tab_overrides.get(tab)
        return self.for_llm_target(override) if override else self

    def for_llm_target(self, target):
        provider, model = target['provider'], target.get('model', '')
        if provider not in ('chatgpt', *API_PROVIDERS):
            raise ValueError('Nhà cung cấp LLM không hợp lệ.')
        values = {f'{provider}_model': model} if model and provider in API_PROVIDERS else {}
        return replace(self, llm_provider=provider, **values)

    def require_llm(self, target=None) -> None:
        if target and target['provider'] != self.llm_provider:
            raise ValueError('Đổi lại nhà cung cấp LLM của yêu cầu này trong Settings để chạy tiếp.')
        if self.llm_provider == 'chatgpt':
            self.require_chatgpt()
        elif not self.llm_allowed:
            if self.llm_provider == 'ollama':
                raise ValueError('Lưu Base URL và model Ollama LAN trong Settings trước khi gửi.')
            credentials = ('Account ID và API key của Cloudflare Workers AI' if self.llm_provider == 'cloudflare'
                           else f'{API_PROVIDERS[self.llm_provider]} API key')
            raise ValueError(f'Lưu {credentials} trong Settings trước khi gửi.')

    def require_llm_attachments(self) -> None:
        if self.llm_provider in API_PROVIDERS:
            raise ValueError(f'{API_PROVIDERS[self.llm_provider]} chỉ nhận văn bản. Hãy bỏ file và ảnh trước khi gửi.')
        self.require_chatgpt_attachments()

    @classmethod
    def load(cls) -> "Settings":
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError('settings.json must be an object')
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError):
            log.exception("Ignoring unreadable settings file")
            return cls()
        # One-time migration from the former global ChatGPT settings.  Each tab can
        # diverge after this file is saved again.
        migrations = {
            'chatgpt_power': ('summary_chatgpt_power', 'chat_chatgpt_power', 'vocab_chatgpt_power'),
            'chatgpt_max_lines': ('summary_max_lines', 'chat_max_lines'),
            'chatgpt_new_chat': ('summary_new_chat',),
            'chatgpt_selected_tab': ('summary_chatgpt_selected_tab',),
        }
        for legacy, targets in migrations.items():
            if legacy in data:
                for target in targets:
                    data.setdefault(target, data[legacy])
        provider = data.get('llm_provider')
        if isinstance(provider, str) and provider in API_PROVIDERS:
            data.setdefault(f'{provider}_setup_complete', True)
        overrides = data.get('llm_tab_overrides')
        if isinstance(overrides, dict):
            data['llm_tab_overrides'] = {tab: value for tab, value in overrides.items()
                if tab in LLM_TABS and isinstance(value, dict) and value.get('provider') in ('chatgpt', *API_PROVIDERS)
                and isinstance(value.get('model', ''), str)}
        else:
            data.pop('llm_tab_overrides', None)
        known = {f.name for f in fields(cls)}
        result = cls(**{k: v for k, v in data.items() if k in known})
        result._baseline = asdict(result)
        return result

    def save(self) -> None:
        try:
            with ProcessLock(SETTINGS_PATH.with_suffix('.lock'), timeout=5):
                values = asdict(self)
                baseline = getattr(self, '_baseline', {})
                try:
                    latest = json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    latest = {}
                latest.update({k: v for k, v in values.items() if baseline.get(k) != v or k not in baseline})
                fd, name = tempfile.mkstemp(dir=SETTINGS_PATH.parent, suffix='.tmp')
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                        json.dump(latest, stream, indent=2)
                    os.replace(name, SETTINGS_PATH)
                finally:
                    if os.path.exists(name):
                        os.unlink(name)
                self._baseline = values
        except OSError:
            log.exception("Could not save settings")
