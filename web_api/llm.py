"""Web LLM dispatch. API credentials stay in the local backend."""
from __future__ import annotations

import asyncio
import json
import time

import httpx

from caption import chatgpt
from caption.settings import API_MODEL_CHOICES, API_PROVIDERS, ollama_base_url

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
OLLAMA_ERRORS = {
    400: 'Ollama LAN từ chối nội dung gửi (HTTP 400). Kiểm tra model và thử với câu hỏi ngắn hơn.',
    403: 'Máy chủ Ollama từ chối truy cập. Kiểm tra máy khách có cùng mạng LAN với máy chủ.',
    404: 'Ollama không tìm thấy model. Bấm Tải model trong Settings để xem các model trên máy chủ.',
    502: 'Máy chủ LAN chưa kết nối được với Ollama. Kiểm tra Ollama có đang chạy trên máy chủ.',
}
OLLAMA_TRANSCRIPT_CHARS = 8000
OLLAMA_CHUNK_CHARS = 4000
OLLAMA_DIRECT_CHARS = 16000
OLLAMA_REQUEST_TIMEOUT = 300


class OllamaContextLengthError(ValueError):
    def __init__(self):
        super().__init__('Nội dung gửi vượt giới hạn ngữ cảnh của model Ollama. Giảm số dòng transcript '
                         'gửi kèm, rút ngắn nội dung hoặc chọn model có ngữ cảnh lớn hơn.')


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


def ollama_models(base_url):
    base_url = ollama_base_url(base_url)
    if not base_url:
        raise ValueError('Nhập Base URL Ollama LAN trước khi tải model.')
    try:
        response = httpx.get(f'{base_url}/models', timeout=8, trust_env=False, follow_redirects=False)
        response.raise_for_status()
        ids = sorted({item['id'] for item in response.json()['data'] if isinstance(item['id'], str)}, key=str.casefold)
        return [{'id': model, 'name': model} for model in ids]
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError):
        raise ValueError('Không tải được model Ollama LAN. Kiểm tra Base URL, mạng LAN và trạng thái Ollama trên máy chủ.') from None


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
    if model not in API_MODEL_CHOICES['cloudflare']:
        raise ValueError('Mô hình Cloudflare Workers AI không hợp lệ.')
    return await _stream_completion(f'{CLOUDFLARE_URL}/{account_id}/ai/v1/chat/completions',
                                    key, model, messages, on_partial, API_PROVIDERS['cloudflare'], CLOUDFLARE_ERRORS)


async def _groq_completion(key, model, messages, on_partial):
    if model not in API_MODEL_CHOICES['groq']:
        raise ValueError('Mô hình Groq Cloud không hợp lệ.')
    return await _stream_completion(GROQ_URL, key, model, messages, on_partial, API_PROVIDERS['groq'], GROQ_ERRORS)


async def _ollama_completion(base_url, model, messages, on_partial, *, max_tokens=None):
    options = {'reasoning_effort': 'none'}
    if max_tokens is not None:
        options['max_tokens'] = max_tokens
        options['temperature'] = 0
    async with asyncio.timeout(OLLAMA_REQUEST_TIMEOUT):
        return await _stream_completion(f'{ollama_base_url(base_url)}/chat/completions', '', model, messages, on_partial,
                                        API_PROVIDERS['ollama'], OLLAMA_ERRORS, read_timeout=OLLAMA_REQUEST_TIMEOUT,
                                        trust_env=False, request_options=options)


async def _ollama_with_context(base_url, model, messages, on_partial, on_status, task, cancel):
    if sum(len(item['content']) for item in messages) <= OLLAMA_DIRECT_CHARS:
        try:
            return await _ollama_completion(base_url, model, messages, on_partial)
        except OllamaContextLengthError:
            pass

    # Keep notes from separate parts until synthesis so a later part cannot
    # discard evidence found earlier.
    if len(messages) == 1:
        source = messages[0]['content']
    else:
        source = '\n\n'.join(f"[{item['role']}]\n{item['content']}" for item in messages)
    task = task or messages[-1]['content']
    if len(task) > 1800:
        task = task[:800] + '\n[…]\n' + task[-800:]

    offset, chunk_size, notes = 0, OLLAMA_CHUNK_CHARS, []
    while offset < len(source):
        if cancel and cancel.is_set():
            raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
        end = min(offset + chunk_size, len(source))
        if end < len(source):
            boundary = source.rfind('\n', offset + chunk_size // 2, end)
            if boundary < 0:
                boundary = source.rfind(' ', offset + chunk_size // 2, end)
            if boundary >= 0:
                end = boundary + 1
        on_status(f'Ollama LAN đang xử lý prompt theo từng phần · {100 * offset // len(source)}%')
        part_messages = [
            {'role': 'system', 'content': (
                'You are selecting evidence for a later answer. The excerpt is only part of the document. '
                'Copy sentences from this excerpt that contribute even a partial answer to the goal. '
                'Keep original wording, subjects, numbers, and the relationships between them. '
                'Omit irrelevant repetition. Use at most 512 tokens.'
            )},
            {'role': 'user', 'content': (
                f'Goal: {task}\n\nExcerpt:\n<part>\n{source[offset:end]}\n</part>\n\n'
                'Which lines from this excerpt provide evidence for the goal? Quote them verbatim.'
            )},
        ]
        try:
            extract = await _ollama_completion(base_url, model, part_messages, None, max_tokens=512)
        except OllamaContextLengthError:
            if chunk_size <= 500:
                raise
            chunk_size = max(500, chunk_size // 2)
            continue
        if extract.upper() != 'NONE':
            notes.append(extract)
        offset = end

    while len(notes) > 1 and sum(len(note) + 2 for note in notes) > OLLAMA_CHUNK_CHARS:
        on_status('Ollama LAN đang thu gọn ghi chú để tổng hợp…')
        merged = []
        for index in range(0, len(notes) - 1, 2):
            if cancel and cancel.is_set():
                raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
            pair = '\n\n'.join(notes[index:index + 2])
            instruction = (
                f'<notes>\n{pair}\n</notes>\n\n<task>\n{task}\n</task>\n\n'
                'Combine both sets of notes in their original order. Keep evidence needed for the task, '
                'especially exact names, numbers, quotes, and code. Return only compact notes in at most 512 tokens.'
            )
            merged.append(await _ollama_completion(base_url, model, [{'role': 'user', 'content': instruction}],
                                                   None, max_tokens=512))
        notes = merged + notes[2 * len(merged):]
    if cancel and cancel.is_set():
        raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
    on_status('Ollama LAN đang tổng hợp câu trả lời…')
    combined = '\n\n'.join(notes)
    final = ('Answer the original request using the task and the notes from all processed parts below. '
             'An item absent from one part may be stated in another. Keep explicitly stated facts. '
             'Follow the requested language and output format exactly. Return the answer only.\n\n'
             f'<task>\n{task}\n</task>\n\n<notes>\n{combined}\n</notes>')
    return await _ollama_completion(base_url, model, [{'role': 'user', 'content': final}], on_partial)


async def _stream_completion(url, key, model, messages, on_partial, label, errors, *,
                             read_timeout=90, trust_env=True, request_options=None):
    answer = []
    completed = False
    last_update = 0.0
    headers = {'Accept': 'text/event-stream'}
    if key:
        headers['Authorization'] = f'Bearer {key}'
    async with httpx.AsyncClient(timeout=httpx.Timeout(read_timeout, connect=15), trust_env=trust_env) as client:
        async with client.stream('POST', url,
                headers=headers, json={'model': model, 'messages': messages, 'stream': True, **(request_options or {})}) as response:
            if response.status_code != 200:
                if errors is OLLAMA_ERRORS and response.status_code == 400:
                    async for chunk in response.aiter_bytes(chunk_size=2048):
                        if b'longer than the context length' in chunk.lower():
                            raise OllamaContextLengthError()
                        break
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


async def _cancellable_completion(completion, cancel, timeout=180):
    task = asyncio.create_task(completion)
    try:
        async with asyncio.timeout(timeout):
            while not task.done():
                if cancel and cancel.is_set():
                    raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
                await asyncio.wait({task}, timeout=.15)
            return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def ask(settings, target, prompt, attachments, on_status, *, history=(), ollama_task='', **options):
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
        elif provider == 'ollama':
            completion = _ollama_with_context(settings.ollama_base_url, target['model'], messages, on_partial,
                                              on_status, ollama_task, cancel)
        else:
            completion = _completion(settings.openrouter_api_key, target['model'], messages, on_partial)
        return asyncio.run(_cancellable_completion(completion, cancel, timeout=None if provider == 'ollama' else 180))
    except (httpx.TimeoutException, TimeoutError):
        raise ValueError(f'{label} phản hồi quá thời gian chờ. Hãy thử lại.') from None
    except (httpx.HTTPError, httpx.InvalidURL, json.JSONDecodeError, AttributeError, TypeError, KeyError):
        raise ValueError(f'Không kết nối được {label} hoặc dữ liệu trả về không hợp lệ.') from None
