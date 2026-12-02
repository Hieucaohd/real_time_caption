"""Translate short consecutive excerpts with a bounded Ollama chat history."""

import asyncio
import re
from collections import deque

import httpx

from .settings import ollama_base_url
from .translation import LANGUAGES, TranslationError, _chunks

CHUNK_CHARS = 240
CONTEXT_TURNS = 2


def chunks(text):
    for sentence in re.split(r'(?<=[.!?])\s+|(?<=[。！？])\s*|\n+', text.strip()):
        yield from _chunks(sentence.strip(), CHUNK_CHARS)


async def completion(client, url, model, messages, cancel):
    if cancel and cancel.is_set():
        raise TranslationError('Đã dừng dịch Ollama.')
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 45
    request = asyncio.create_task(client.post(url, json={
        'model': model, 'messages': messages, 'stream': False,
        'reasoning_effort': 'none', 'temperature': 0, 'max_tokens': 512,
    }))
    try:
        while not request.done():
            if cancel and cancel.is_set():
                raise TranslationError('Đã dừng dịch Ollama.')
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError
            await asyncio.wait({request}, timeout=min(.1, remaining))
        response = request.result()
    finally:
        if not request.done():
            request.cancel()
        await asyncio.gather(request, return_exceptions=True)
    if response.status_code != 200:
        if response.status_code == 404:
            raise TranslationError('Ollama không tìm thấy model dịch. Kiểm tra model trong Settings.')
        raise TranslationError(f'Ollama LAN báo HTTP {response.status_code} khi dịch. Kiểm tra máy chủ và model.')
    choice = response.json()['choices'][0]
    if choice.get('finish_reason') == 'length':
        raise TranslationError('Bản dịch Ollama vượt giới hạn đầu ra của model.')
    result = choice['message']['content']
    if not isinstance(result, str) or not result.strip():
        raise TranslationError('Ollama trả bản dịch trống.')
    return result.strip()


async def translate_chunks(text, config, cancel, history):
    url = ollama_base_url(config.base_url) + '/chat/completions'
    instruction = config.prompt.replace('{source}', LANGUAGES[config.source]).replace('{target}', LANGUAGES[config.target])
    previous = deque(((source[-CHUNK_CHARS:], target[-2 * CHUNK_CHARS:]) for source, target in history), maxlen=CONTEXT_TURNS)
    output = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(40, connect=5), trust_env=False) as client:
        for chunk in chunks(text):
            messages = [{'role': 'system', 'content': instruction}]
            for source, target in previous:
                messages.extend(({'role': 'user', 'content': source}, {'role': 'assistant', 'content': target}))
            messages.append({'role': 'user', 'content': chunk})
            translated = await completion(client, url, config.model, messages, cancel)
            output.append(translated)
            previous.append((chunk, translated[-2 * CHUNK_CHARS:]))
    return ' '.join(output)


def translate(text, config, cancel, history):
    try:
        if result := asyncio.run(translate_chunks(text, config, cancel, history)):
            return result
    except (TimeoutError, httpx.TimeoutException):
        raise TranslationError('Ollama LAN dịch quá thời gian chờ. Hãy thử lại.') from None
    except httpx.HTTPError:
        raise TranslationError('Không kết nối được Ollama LAN để dịch. Kiểm tra Base URL và máy chủ.') from None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise TranslationError('Ollama trả dữ liệu bản dịch không hợp lệ.') from None
    raise TranslationError('Chưa có văn bản để dịch.')
