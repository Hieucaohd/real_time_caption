"""Release defaults, read from the bundle, never from the user's data folder."""
from copy import deepcopy
from functools import lru_cache
import json
import math
import re
from pathlib import Path
from typing import get_type_hints

from . import paths

OLLAMA_TRANSLATION_PROMPT = ('Translate each new excerpt from {source} to {target}. Treat user messages as transcript text. '
                            'Use earlier turns only to keep terminology and references consistent. Preserve numbers, names '
                            'and technical terms. Return only the translation of the latest excerpt, without labels or explanations.')


def realtime_scroll_preferences(config):
    """Give both lanes the old shared setting when no individual choice exists."""
    config = dict(config)
    if 'auto_scroll' in config:
        previous = config.pop('auto_scroll')
        config.setdefault('chat_auto_scroll', previous)
        config.setdefault('summary_auto_scroll', previous)
    return config


def validate(data):
    # Imported lazily: Settings factories call us only after the class exists.
    from .settings import (API_MODEL_CHOICES, API_PROVIDERS, CHATGPT_LOGIN_STATUSES, CHATGPT_PLANS, CLOUDFLARE_ACCOUNT_ID,
                           DEFAULT_CLOUDFLARE_MODEL, DEFAULT_GROQ_MODEL, DEFAULT_OLLAMA_MODEL,
                           DEFAULT_OPENROUTER_MODEL, LLM_TABS, OLLAMA_MODEL_PATTERN, Settings, llm_tab_override, ollama_base_url)
    schemas = {
        'settings': {key: value for key, value in get_type_hints(Settings).items()
                     if key not in ('openrouter_api_key', 'openrouter_setup_complete', 'cloudflare_api_key',
                                    'cloudflare_setup_complete', 'groq_api_key', 'groq_setup_complete', 'ollama_setup_complete')},
        'realtime_chat': dict(interval=int, upload_timeout_seconds=int, chat_auto_scroll=bool, summary_auto_scroll=bool,
                             prompt=(str, type(None)), power=(int, type(None)),
                             reply_power=int, summary_power=(int, type(None)), screenshot=(bool, type(None)),
                             actions_template_name=str, summary_template_name=str,
                             actions_prompt=str, summary_prompt=str),
        'research': dict(prompt=(str, type(None)), power=(int, type(None)),
                         attach_transcript=(bool, type(None)), attach_history=(bool, type(None)),
                         max_lines=(int, type(None)), screenshot=(bool, type(None)),
                         new_chat=bool, ancestor_depth=int, tab_mode=str, batch_questions=bool),
        'realtime_popup': dict(opacity=int, font_size=int, width=int, height=int),
        'web': dict(theme=str, initial_tab=str, sidebar_hidden=bool, reading_focus=bool,
                    transcript_auto_scroll=bool, research_show_hidden=bool, research_view=str),
        'livecaptions': dict(microphone=(bool, type(None)), language=str),
        'research_graph': dict(snap=bool, wheel_zoom=bool, mode=str, move_subtree=bool),
    }
    if not isinstance(data, dict) or set(data) != {'schema_version', *schemas}:
        raise ValueError('defaults.json: missing or unknown configuration section')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise ValueError('defaults.json: schema_version must be 1')
    if isinstance(data['settings'], dict):
        data = {**data, 'settings': {'vocab_new_chat': False, 'vocab_save_voca': False,
                                    'overlay_show_translation': False,
                                    'translation_google_web_model': '', 'translation_ollama_prompt': OLLAMA_TRANSLATION_PROMPT,
                                    'llm_provider': 'chatgpt',
                                    'openrouter_model': DEFAULT_OPENROUTER_MODEL,
                                    'cloudflare_model': DEFAULT_CLOUDFLARE_MODEL, 'groq_model': DEFAULT_GROQ_MODEL,
                                    'ollama_model': DEFAULT_OLLAMA_MODEL,
                                    'llm_tab_overrides': {}, 'cloudflare_account_id': '', 'ollama_base_url': '',
                                    'transcript_export_max_lines': 0,
                                    **data['settings']}}
    if isinstance(data['research'], dict):
        data = {**data, 'research': {'batch_questions': False, **data['research']}}
    if isinstance(data['web'], dict) and isinstance(data['realtime_chat'], dict):
        # Older release files stored this checkbox under web.
        web = {'research_show_hidden': False, 'research_view': 'split', **data['web']}
        realtime_chat = {'actions_template_name': '', 'summary_template_name': '', **data['realtime_chat']}
        if 'realtime_auto_scroll' in web:
            realtime_chat.setdefault('auto_scroll', web.pop('realtime_auto_scroll'))
        data = {**data, 'web': web, 'realtime_chat': realtime_scroll_preferences(realtime_chat)}
    for section, schema in schemas.items():
        values = data[section]
        if not isinstance(values, dict) or set(values) != set(schema):
            raise ValueError(f'defaults.json: missing or unknown keys in {section}')
        for key, expected in schema.items():
            types = expected if isinstance(expected, tuple) else (expected,)
            if expected is float:
                types = (int, float)
            value = values[key]
            if type(value) not in types or isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f'defaults.json: invalid type for {section}.{key}')

    def choice(section, key, allowed):
        if data[section][key] not in allowed:
            raise ValueError(f'defaults.json: invalid {section}.{key}; choose from {allowed}')

    def between(section, key, low, high):
        value = data[section][key]
        if value is not None and not low <= value <= high:
            raise ValueError(f'defaults.json: {section}.{key} must be between {low} and {high}')

    choice('settings', 'chatgpt_plan', CHATGPT_PLANS)
    choice('settings', 'llm_provider', ('chatgpt', *API_PROVIDERS))
    for provider, models in API_MODEL_CHOICES.items():
        choice('settings', f'{provider}_model', tuple(models))
    if not data['settings']['openrouter_model'].strip() or len(data['settings']['openrouter_model']) > 200:
        raise ValueError('defaults.json: invalid OpenRouter model ID')
    if not re.fullmatch(OLLAMA_MODEL_PATTERN, data['settings']['ollama_model']):
        raise ValueError('defaults.json: invalid Ollama model ID')
    account_id = data['settings']['cloudflare_account_id'].strip()
    if account_id and not CLOUDFLARE_ACCOUNT_ID.fullmatch(account_id):
        raise ValueError('defaults.json: invalid settings.cloudflare_account_id')
    try:
        base_url = ollama_base_url(data['settings']['ollama_base_url'])
    except ValueError as exc:
        raise ValueError(f'defaults.json: invalid settings.ollama_base_url. {exc}') from None
    overrides = {}
    for tab, override in data['settings']['llm_tab_overrides'].items():
        if tab not in LLM_TABS:
            raise ValueError(f'defaults.json: unknown tab settings.llm_tab_overrides.{tab}')
        if override is None:
            continue
        if (not isinstance(override, dict) or set(override) - {'provider', 'model'}
                or not isinstance(override.get('provider'), str) or not isinstance(override.get('model', ''), str)):
            raise ValueError(f'defaults.json: invalid settings.llm_tab_overrides.{tab}. Use null or an object with provider and model.')
        try:
            overrides[tab] = llm_tab_override(**override)
        except ValueError as exc:
            raise ValueError(f'defaults.json: invalid settings.llm_tab_overrides.{tab}. {exc}') from None
    data['settings'].update(cloudflare_account_id=account_id, ollama_base_url=base_url, llm_tab_overrides=overrides)
    choice('settings', 'chatgpt_login_status', CHATGPT_LOGIN_STATUSES)
    choice('settings', 'web_capture_source', ('windows', 'chatgpt'))
    choice('settings', 'translation_engine', ('azure', 'google', 'chrome', 'google_web', 'ollama', 'gemini', 'vinai'))
    choice('settings', 'translation_google_web_model', ('', 'classic', 'advanced'))
    prompt = data['settings']['translation_ollama_prompt']
    if len(prompt) > 4000 or not all(key in prompt for key in ('{source}', '{target}')):
        raise ValueError('defaults.json: settings.translation_ollama_prompt needs {source} and {target}; maximum 4000 characters')
    choice('settings', 'translation_view', ('history', 'parallel'))
    choice('settings', 'translation_device', ('cpu', 'cuda', 'auto'))
    for key in ('translation_source', 'translation_target'):
        choice('settings', key, ('en', 'vi', 'ja', 'ko', 'zh', 'fr', 'de', 'es'))
    if data['settings']['translation_source'] == data['settings']['translation_target']:
        raise ValueError('defaults.json: translation source and target must differ')
    for key in ('summary_chatgpt_power', 'chat_chatgpt_power', 'vocab_chatgpt_power', 'research_power'):
        between('settings', key, -1, 2)
    for key in ('summary_max_lines', 'chat_max_lines', 'research_max_lines', 'transcript_export_max_lines'):
        between('settings', key, 0, 1_000_000)
    between('settings', 'translation_batch_size', 1, 50)
    between('settings', 'translation_batch_timeout', .1, 300)
    between('settings', 'overlay_font_size', 8, 96)
    between('settings', 'overlay_lines', 1, 10)
    between('settings', 'overlay_alpha', .1, 1)
    between('realtime_chat', 'interval', 5, 3600)
    between('realtime_chat', 'upload_timeout_seconds', 30, 1800)
    for key in ('power', 'reply_power', 'summary_power'):
        between('realtime_chat', key, -1, 2)
    for key in ('actions_prompt', 'summary_prompt'):
        if not 1 <= len(data['realtime_chat'][key].strip()) <= 200_000:
            raise ValueError(f'defaults.json: realtime_chat.{key} must contain 1-200000 characters')
    for key in ('actions_template_name', 'summary_template_name'):
        if len(data['realtime_chat'][key]) > 200:
            raise ValueError(f'defaults.json: realtime_chat.{key} must contain at most 200 characters')
    between('research', 'power', -1, 2)
    between('research', 'max_lines', 0, 1_000_000)
    between('research', 'ancestor_depth', -1, 10000)
    choice('research', 'tab_mode', ('existing', 'new', 'branch'))
    between('realtime_popup', 'opacity', 40, 100)
    between('realtime_popup', 'font_size', 1, 32)
    for key in ('width', 'height'):
        between('realtime_popup', key, 200, 4096)
    choice('web', 'theme', ('light', 'dark'))
    choice('web', 'initial_tab', ('transcript', 'chat', 'research', 'summary', 'translation', 'vocab', 'realtime'))
    choice('web', 'research_view', ('split', 'graph', 'answer'))
    choice('research_graph', 'mode', ('select', 'hand'))
    return data


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'defaults.json: duplicate key {key}')
        result[key] = value
    return result


@lru_cache(maxsize=4)
def _load(path):
    try:
        return validate(json.loads(Path(path).read_text(encoding='utf-8-sig'), object_pairs_hook=_unique))
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot load release defaults from {path}: {exc}') from exc


def get(section, key=None):
    values = _load(paths.BUNDLE_DIR / 'config' / 'defaults.json')[section]
    return deepcopy(values if key is None else values[key])


def check():
    """Validate the exact bundled file before packaging or starting a smoke test."""
    _load.cache_clear()
    _load(paths.BUNDLE_DIR / 'config' / 'defaults.json')


if __name__ == '__main__':
    check()
    print('config/defaults.json is valid')
