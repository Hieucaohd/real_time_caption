"""Web LLM dispatch. API credentials stay in the local backend."""
from __future__ import annotations

import asyncio
import json
import time

import httpx

from caption import chatgpt
from caption.settings import API_PROVIDERS, DEFAULT_CLOUDFLARE_MODEL, DEFAULT_GROQ_MODEL

API_URL = 'https://openrouter.ai/api/v1'
CLOUDFLARE_URL = 'https://api.cloudflare.com/client/v4/accounts'
GROQ_URL = 'https://api.groq.com/openai/v1/chat/completions'
ERRORS = {
    401: 'OpenRouter từ chối API key. Kiểm tra khóa trong Settings.',
    402: 'OpenRouter báo khóa hoặc tài khoản không đủ tín dụng cho mô hình này.',
    403: 'OpenRouter từ chối quyền dùng mô hình này.',
    404: 'OpenRouter không tìm thấy mô hình hoặc không có nhà cung cấp phù hợp.',
    429: 'OpenRouter đã giới hạn lượt gọi. Thử lại sau.',
}
CLOUDFLARE_ERRORS = {
    401: 'Cloudflare từ chối API key. Kiểm tra khóa trong Settings.',
    403: 'Cloudflare từ chối quyền truy cập. Kiểm tra Account ID và quyền Workers AI của API key.',
    404: 'Cloudflare không tìm thấy tài khoản hoặc mô hình Workers AI.',
    429: 'Cloudflare Workers AI đã giới hạn lượt gọi. Thử lại sau.',
}
GROQ_ERRORS = {
    401: 'Groq Cloud từ chối API key. Kiểm tra khóa trong Settings.',
    403: 'Groq Cloud từ chối quyền truy cập. Kiểm tra quyền của API key trong dự án Groq.',
    404: 'Groq Cloud không tìm thấy mô hình hoặc khóa chưa có quyền dùng mô hình.',
    429: 'Groq Cloud đã giới hạn lượt gọi. Thử lại sau.',
}


def model_catalog():
    try:
        response = httpx.get(f'{API_URL}/models', timeout=12)
        response.raise_for_status()
        return sorted(
            [{'id': model['id'], 'name': model.get('name') or model['id']}
             for model in response.json()['data']
             if 'text' in model.get('architecture', {}).get('input_modalities', [])
             and 'text' in model.get('architecture', {}).get('output_modalities', [])],
            key=lambda model: model['name'].casefold())
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise ValueError('Không tải được danh sách mô hình OpenRouter. Bạn vẫn có thể nhập ID mô hình.') from None


def recent_messages(pairs):
    """Replay a bounded window of completed text turns in chronological order."""
    remaining, messages = 24000, []
    for question, answer in reversed(pairs[-12:]):
        if len(question) + len(answer) > remaining:
            break
        messages.extend(({'role': 'assistant', 'content': answer}, {'role': 'user', 'content': question}))
        remaining -= len(question) + len(answer)
    return list(reversed(messages))


async def _completion(key, model, messages, on_partial):
    return await _stream_completion(f'{API_URL}/chat/completions', key, model, messages, on_partial,
                                    API_PROVIDERS['openrouter'], ERRORS)


async def _cloudflare_completion(account_id, key, model, messages, on_partial):
    if model != DEFAULT_CLOUDFLARE_MODEL:
        raise ValueError('Mô hình Cloudflare Workers AI không hợp lệ.')
    return await _stream_completion(f'{CLOUDFLARE_URL}/{account_id}/ai/v1/chat/completions',
                                    key, model, messages, on_partial, API_PROVIDERS['cloudflare'], CLOUDFLARE_ERRORS)


async def _groq_completion(key, model, messages, on_partial):
    if model != DEFAULT_GROQ_MODEL:
        raise ValueError('Mô hình Groq Cloud không hợp lệ.')
    return await _stream_completion(GROQ_URL, key, model, messages, on_partial, API_PROVIDERS['groq'], GROQ_ERRORS)


async def _stream_completion(url, key, model, messages, on_partial, label, errors):
    answer = []
    completed = False
    last_update = 0.0
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=15)) as client:
        async with client.stream('POST', url,
                headers={'Authorization': f'Bearer {key}', 'Accept': 'text/event-stream'},
                json={'model': model, 'messages': messages, 'stream': True}) as response:
            if response.status_code != 200:
                raise ValueError(errors.get(response.status_code, f'{label} báo lỗi HTTP {response.status_code}.'))
            async for line in response.aiter_lines():
                if not line.startswith('data:'):
                    continue
                data = line[5:].strip()
                if data == '[DONE]':
                    completed = True
                    break
                payload = json.loads(data)
                if payload.get('error'):
                    code = payload['error'].get('code')
                    raise ValueError(errors.get(code, f'{label} báo lỗi khi tạo câu trả lời.'))
                for choice in payload.get('choices') or ():
                    if choice.get('finish_reason') == 'error':
                        raise ValueError(f'{label} báo lỗi khi tạo câu trả lời.')
                    if choice.get('finish_reason'):
                        completed = True
                    text = choice.get('delta', {}).get('content')
                    if isinstance(text, str) and text:
                        answer.append(text)
                        if on_partial and time.monotonic() - last_update >= .12:
                            on_partial(''.join(answer))
                            last_update = time.monotonic()
    if not completed:
        raise ValueError(f'{label} ngắt kết nối trước khi hoàn tất câu trả lời. Hãy thử lại.')
    if not (result := ''.join(answer).strip()):
        raise ValueError(f'{label} trả về câu trả lời trống. Hãy thử lại.')
    return result


async def _cancellable_completion(completion, cancel):
    task = asyncio.create_task(completion)
    try:
        async with asyncio.timeout(180):
            while not task.done():
                if cancel and cancel.is_set():
                    raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
                await asyncio.wait({task}, timeout=.15)
            return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def ask(settings, target, prompt, attachments, on_status, *, history=(), **options):
    settings.require_llm(target)
    if target['provider'] == 'chatgpt':
        return chatgpt.ask(prompt, attachments, on_status, **options)
    if attachments:
        settings.require_llm_attachments()
    cancel = options.get('cancel_event')
    if cancel and cancel.is_set():
        raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
    provider = target['provider']
    label = API_PROVIDERS[provider]
    on_status(f'Đang chờ {label} trả lời…')
    messages = [*history, {'role': 'user', 'content': prompt}]
    on_partial = options.get('on_partial')
    try:
        if provider == 'cloudflare':
            completion = _cloudflare_completion(settings.cloudflare_account_id, settings.cloudflare_api_key,
                                                target['model'], messages, on_partial)
        elif provider == 'groq':
            completion = _groq_completion(settings.groq_api_key, target['model'], messages, on_partial)
        else:
            completion = _completion(settings.openrouter_api_key, target['model'], messages, on_partial)
        return asyncio.run(_cancellable_completion(completion, cancel))
    except (httpx.TimeoutException, TimeoutError):
        raise ValueError(f'{label} phản hồi quá thời gian chờ. Hãy thử lại.') from None
    except (httpx.HTTPError, json.JSONDecodeError, AttributeError, TypeError, KeyError):
        raise ValueError(f'Không kết nối được {label} hoặc dữ liệu trả về không hợp lệ.') from None
