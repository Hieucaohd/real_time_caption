"""API provider routing, text contexts and local key handling."""
import asyncio
import json
import re
import threading
import time
import unittest
from unittest.mock import patch

import httpx
import test_web_api as fixtures
from caption.settings import API_PROVIDERS, DEFAULT_OPENROUTER_MODEL, Settings
from web_api import llm


class TextProviderCases:
    setUp = fixtures.WebApiTests.setUp
    tearDown = fixtures.WebApiTests.tearDown
    post = fixtures.WebApiTests.post
    wait_job = fixtures.WebApiTests.wait_job

    def test_setup_saves_provider_without_credentials_even_when_it_is_the_release_default(self):
        from caption import settings
        settings.SETTINGS_PATH.write_text('{}', encoding='utf-8')
        original_get = settings.defaults.get

        def release_default(section, key=None):
            return self.provider if (section, key) == ('settings', 'llm_provider') else original_get(section, key)

        with patch.object(settings.defaults, 'get', side_effect=release_default):
            flag = f'{self.provider}_setup_complete'
            self.assertFalse(getattr(Settings.load(), flag))
            response = self.client.patch('/api/settings', headers=self.headers, json={'llm_provider': self.provider})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()[flag])
            self.assertFalse(response.json()['llm_allowed'])
            self.assertFalse(response.json().get(f'{self.provider}_key_saved'))
            self.assertTrue(getattr(Settings.load(), flag))
            result = self.post(f'/api/conversations/{self.cid}/jobs', {'kind': 'chat', 'message': 'Test'})
            self.assertEqual(result.status_code, 400)

            settings.SETTINGS_PATH.write_text('{}', encoding='utf-8')
            with patch('caption.chatgpt.require_browser_login'):
                selected = self.post('/api/chatgpt/login-status', {'chatgpt_plan': 'plus', 'select_provider': True})
            self.assertEqual(selected.status_code, 200, selected.text)
            self.assertEqual(selected.json()['settings']['llm_provider'], 'chatgpt')

    def enable(self):
        field = f'{self.provider}_api_key'
        saved = self.client.patch('/api/settings', headers=self.headers, json={
            'llm_provider': self.provider, field: 'dummy-key', **self.account,
            f'{self.provider}_model': self.model,
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(saved.json()['llm_allowed'])
        self.assertTrue(saved.json()[f'{self.provider}_key_saved'])
        self.assertNotIn(field, saved.json())
        self.assertNotIn('dummy-key', self.client.get('/api/bootstrap').text)
        invalid = self.client.patch('/api/settings', headers=self.headers, json={
            'llm_provider': 123, field: 'invalid-input-secret',
        })
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn('invalid-input-secret', invalid.text)
        settings = Settings.load()
        self.assertEqual(getattr(settings, field), 'dummy-key')
        settings.chatgpt_login_status = 'signed_out'
        settings.save()

    def until(self, get):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if result := get():
                return result
            time.sleep(.02)
        self.fail('API provider worker did not finish')

    def fake_inference(self, complete):
        if self.provider == 'openrouter':
            return patch('web_api.llm._completion', side_effect=complete)
        if self.provider == 'groq':
            return patch('web_api.llm._groq_completion', side_effect=complete)

        async def cloudflare(account_id, key, model, messages, partial):
            self.assertEqual(account_id, self.account['cloudflare_account_id'])
            return await complete(key, model, messages, partial)

        return patch('web_api.llm._cloudflare_completion', side_effect=cloudflare)

    def test_three_jobs_and_research_use_only_text_and_save_answers(self):
        self.enable()
        base = f'/api/conversations/{self.cid}'
        transcript = self.service.conversation(self.cid).folder / 'transcript.txt'
        transcript.write_text('[2026-01-01 00:00:00] A text-only transcript.\n', encoding='utf-8')
        received = []

        async def complete(key, model, messages, partial):
            self.assertEqual((key, model), ('' if self.provider == 'ollama' else 'dummy-key', self.model))
            self.assertTrue(all(isinstance(item['content'], str) for item in messages))
            prompt = messages[-1]['content']
            received.append(prompt)
            if 'ecosystem' in prompt:
                return '[{"word":"ecosystem","translation":"hệ sinh thái"}]'
            return '**Text answer**'

        with self.fake_inference(complete), patch(
                'caption.chatgpt.ask', side_effect=AssertionError('API provider must not use Chrome')):
            for kind, message in [('chat', 'Question'), ('summary', ''), ('vocab', 'ecosystem')]:
                job = self.post(base + '/jobs', {'kind': kind, 'message': message, 'screenshot': True, 'new_chat': True})
                self.assertEqual(job.status_code, 200, job.text)
                result = self.wait_job(job.json()['id'])
                self.assertEqual(result['status'], 'done', result['error'])
            self.assertIn('A text-only transcript', received[1])
            chat = next(m for m in self.service.store.messages(self.cid) if m.kind == 'chat' and m.role == 'bot')
            self.assertEqual(chat.header, f'{API_PROVIDERS[self.provider]} · {self.model}')
            self.assertFalse(chat.response_conversation_url)
            root = self.service.research.store.import_answer(self.cid, chat.id)
            parent = base + '/research/' + root['id']
            result = self.post(parent + '/children', {
                'questions': ['Explain more'], 'excerpt': 'Text answer',
                'config': {'tab_mode': 'branch', 'ancestor_depth': 1, 'screenshot': True},
            })
            self.assertEqual(result.status_code, 200, result.text)
            nid = result.json()[0]['id']
            self.until(lambda: self.service.research.store.get(self.cid, nid)['status'] == 'done')
            node = self.service.research.store.get(self.cid, nid, private=True)
            self.assertEqual(node['config']['llm']['model'], self.model)
            self.assertFalse(node['request']['attachments'])
            self.assertIn('Đoạn được chọn', received[-1])
            self.assertIn('Text answer', received[-1])
            self.assertEqual(self.post(base + '/jobs', {'kind':'chat', 'message':'x', 'files':['image.png']}).status_code, 400)
            self.assertEqual(self.post(base + '/screenshot').status_code, 400)
            self.assertEqual(self.client.post(base + '/files', headers=self.headers,
                                            files={'file': ('test.txt', b'test')}).status_code, 400)
            exported = self.client.get(base + '/export')
            self.assertEqual(exported.status_code, 200)
            restored = self.client.post('/api/conversations/import', headers=self.headers,
                                        files={'file': ('lesson.zip', exported.content)})
            self.assertEqual(restored.status_code, 200, restored.text)
            imported = self.service.research.store.list(restored.json()['id'])
            self.assertEqual(len(imported), 2)
            self.assertTrue(all(item['config']['llm'] == {'provider': self.provider, 'model': self.model}
                                for item in imported))

    def test_realtime_uses_two_text_lanes_without_opening_chrome(self):
        self.enable()
        base = f'/api/conversations/{self.cid}/realtime-chat'
        transcript = self.service.conversation(self.cid).folder / 'transcript.txt'
        transcript.write_text('[2026-01-01 00:00:00] Realtime transcript.\n', encoding='utf-8')
        rt = self.service.realtime_chat

        async def complete(key, model, messages, partial):
            self.assertEqual(model, self.model)
            prompt = messages[-1]['content']
            self.assertIn('Realtime transcript.', prompt)
            if 'KẾT THÚC DỮ LIỆU' in prompt:
                return '{"actions":[{"label":"Explain","prompt":"Explain this"}]}'
            return 'Realtime answer'

        with self.fake_inference(complete), patch(
                'caption.chatgpt.list_chrome_chatgpt_tabs', side_effect=AssertionError('Unexpected Chrome scan')):
            started = self.post(base + '/start')
            self.assertEqual(started.status_code, 200, started.text)
            self.assertFalse(started.json()['attachments_allowed'])
            actions = self.until(lambda: rt.state(self.cid)['actions'])
            self.until(lambda: any(e['kind'] == 'summary' and e['status'] == 'done' for e in rt.store.history(self.cid)))
            sent = self.post(base + '/messages', {'action_id': actions[0]['id']})
            self.assertEqual(sent.status_code, 200, sent.text)
            self.until(lambda: any(e['kind'] == 'chat' and e['status'] == 'done' for e in rt.store.history(self.cid)))
            self.post(base + '/stop')
        self.assertFalse(rt.store.settings(self.cid, rt.defaults())[1]['actions'])
        for provider in API_PROVIDERS:
            self.assertEqual(bool(rt.store.settings(self.cid, rt.defaults(), provider=provider)[1]['actions']),
                             provider == self.provider)


class OpenRouterTests(TextProviderCases, unittest.TestCase):
    provider = 'openrouter'
    model = DEFAULT_OPENROUTER_MODEL
    account = {}

    def test_tab_overrides_route_each_feature_and_inherit_after_reset(self):
        self.enable()
        settings = Settings.load()
        settings.llm_provider = 'chatgpt'
        settings.chatgpt_login_status = 'signed_in'
        settings.save()
        base = f'/api/conversations/{self.cid}'
        override_path = base + '/llm-tabs/'
        for tab in ('summary', 'vocab', 'research', 'realtime'):
            selected = self.client.put(override_path + tab, headers=self.headers,
                json={'provider': 'openrouter', 'model': f'test/{tab}:free'})
            self.assertEqual(selected.status_code, 200, selected.text)
            self.assertEqual(selected.json()['llm_tab_targets']['chat']['provider'], 'chatgpt')
            self.assertNotIn('dummy-key', selected.text)
        other = self.post('/api/conversations', {'title': 'Other lesson'}).json()['id']
        other_base = f'/api/conversations/{other}'
        detail = self.client.get(other_base).json()
        self.assertEqual(detail['llm_tab_overrides'], {})
        self.assertEqual(detail['llm_tab_targets']['summary']['provider'], 'chatgpt')
        self.assertEqual(Settings.load().llm_provider, 'chatgpt')
        other_chat = self.client.put(other_base + '/llm-tabs/chat', headers=self.headers,
                                     json={'provider': 'openrouter'})
        self.assertEqual(other_chat.json()['llm_tab_targets']['chat']['model'], self.model)
        transcript = self.service.conversation(self.cid).folder / 'transcript.txt'
        transcript.write_text('[2026-01-01 00:00:00] Transcript to route.\n', encoding='utf-8')
        path = base + '/files'
        for tab, status in [('chat', 200), ('research', 400), ('realtime', 400)]:
            response = self.client.post(path, params={'ai_tab': tab}, headers=self.headers,
                                        files={'file': ('test.txt', b'test')})
            self.assertEqual(response.status_code, status, response.text)

        calls = []

        async def complete(key, model, messages, partial):
            self.assertEqual(key, 'dummy-key')
            calls.append(model)
            if model == 'test/vocab:free':
                return '[{"word":"ecosystem","translation":"hệ sinh thái"}]'
            return '{"actions":[]}' if 'KẾT THÚC DỮ LIỆU' in messages[-1]['content'] else 'API answer'

        with self.fake_inference(complete), patch('caption.chatgpt.ask', return_value='Browser answer') as browser:
            for kind, message in [('chat', 'Browser question'), ('summary', ''), ('vocab', 'ecosystem')]:
                job = self.post(base + '/jobs', {'kind': kind, 'message': message, 'selected_tab': 'fixture-chat-tab'})
                self.assertEqual(job.status_code, 200, job.text)
                result = self.wait_job(job.json()['id'])
                self.assertEqual(result['status'], 'done', result['error'])
            browser.assert_called_once()
            parent = next(m for m in self.service.store.messages(self.cid) if m.content == 'Browser answer')
            root = self.service.research.store.import_answer(self.cid, parent.id)
            result = self.post(base + '/research/' + root['id'] + '/children', {'questions': ['Explain']})
            self.assertEqual(result.status_code, 200, result.text)
            self.until(lambda: self.service.research.store.get(self.cid, result.json()[0]['id'])['status'] == 'done')
            started = self.post(base + '/realtime-chat/start')
            self.assertEqual(started.status_code, 200, started.text)
            self.assertEqual(started.json()['llm_model'], 'test/realtime:free')
            locked = self.client.put(override_path + 'realtime', headers=self.headers, json={'provider': ''})
            self.assertEqual(locked.status_code, 409, locked.text)
            unrelated = self.client.put(other_base + '/llm-tabs/realtime', headers=self.headers,
                                        json={'provider': 'openrouter', 'model': 'test/other:free'})
            self.assertEqual(unrelated.status_code, 200, unrelated.text)
            self.assertEqual(self.client.get(base + '/realtime-chat').json()['llm_model'], 'test/realtime:free')
            changed = self.client.patch('/api/settings', headers=self.headers, json={'openrouter_model': 'test/changed:free'})
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertTrue(self.client.get(base + '/realtime-chat').json()['running'])
            job = self.post(other_base + '/jobs', {'kind': 'chat', 'message': 'API question'})
            self.assertEqual(job.status_code, 200, job.text)
            self.assertEqual(self.wait_job(job.json()['id'])['status'], 'done')
            browser.assert_called_once()
            self.until(lambda: calls.count('test/realtime:free') >= 2)
            self.post(base + '/realtime-chat/stop')

        self.assertEqual(set(calls), {f'test/{tab}:free' for tab in ('summary', 'vocab', 'research', 'realtime', 'changed')})
        invalid = self.client.put(override_path + 'summary', headers=self.headers,
                                  json={'provider': 'ollama', 'model': 'new line\n'})
        # Check both validation and restoring the inherited provider.
        self.assertEqual(invalid.status_code, 400, invalid.text)
        inherited = self.client.put(override_path + 'summary', headers=self.headers, json={'provider': ''})
        self.assertEqual(inherited.status_code, 200, inherited.text)
        self.assertEqual(inherited.json()['llm_tab_targets']['summary']['provider'], 'chatgpt')
        self.assertNotIn('summary', self.client.get(base).json()['llm_tab_overrides'])
        self.assertEqual(self.client.get(other_base).json()['llm_tab_targets']['realtime']['model'], 'test/other:free')


class CloudflareTests(TextProviderCases, unittest.TestCase):
    provider = 'cloudflare'
    model = '@cf/openai/gpt-oss-120b'
    account = {'cloudflare_account_id': '0123456789abcdef' * 2}

    def test_cloudflare_requires_both_credentials_and_disallows_invalid_account(self):
        def save(values):
            return self.client.patch('/api/settings', headers=self.headers, json=values)

        first = save({'llm_provider': 'cloudflare', **self.account})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertFalse(first.json()['llm_allowed'])
        rejected = save({'cloudflare_account_id': 'bad-account', 'cloudflare_api_key': 'never-echo-this'})
        self.assertEqual(rejected.status_code, 400)
        self.assertNotIn('never-echo-this', rejected.text)
        self.assertFalse(Settings.load().cloudflare_api_key)
        ready = save({'cloudflare_api_key': 'dummy-key'})
        self.assertEqual(ready.status_code, 200, ready.text)
        self.assertTrue(ready.json()['llm_allowed'])
        self.assertFalse(save({'cloudflare_account_id': ''}).json()['llm_allowed'])

    def test_selected_models_persist_independently_and_reject_non_chat_models(self):
        values = {'cloudflare_model': self.model, 'groq_model': 'qwen/qwen3.8-27b'}
        response = self.client.patch('/api/settings', headers=self.headers, json=values)
        self.assertEqual(response.status_code, 200, response.text)
        for field, valid in values.items():
            self.assertEqual(response.json()[field], valid)
            self.assertEqual(getattr(Settings.load(), field), valid)
        for field, invalid in {'cloudflare_model': '@cf/baai/bge-base-en-v1.5',
                               'groq_model': 'meta-llama/llama-prompt-guard-2-86m'}.items():
            rejected = self.client.patch('/api/settings', headers=self.headers, json={field: invalid})
            self.assertEqual(rejected.status_code, 400)
            self.assertEqual(getattr(Settings.load(), field), values[field])


class GroqTests(TextProviderCases, unittest.TestCase):
    provider = 'groq'
    model = 'openai/gpt-oss-120b'
    account = {}


class OllamaTests(TextProviderCases, unittest.TestCase):
    provider = 'ollama'
    model = 'local-assistant:4b'
    base_url = 'http://192.168.1.20:11434'

    def enable(self):
        response = self.client.patch('/api/settings', headers=self.headers, json={
            'llm_provider': self.provider, 'ollama_base_url': self.base_url, 'ollama_model': self.model,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['ollama_base_url'], self.base_url + '/v1')
        self.assertTrue(response.json()['llm_allowed'])
        self.assertNotIn('ollama_key_saved', response.json())
        settings = Settings.load()
        settings.chatgpt_login_status = 'signed_out'
        settings.save()

    def fake_inference(self, complete):
        async def ollama(base_url, model, messages, partial):
            self.assertEqual(base_url, self.base_url + '/v1')
            return await complete('', model, messages, partial)
        return patch('web_api.llm._ollama_completion', side_effect=ollama)

    def test_lan_discovery_and_url_validation(self):
        path = '/api/ollama/models'
        data = {'data': [{'id': self.model}, {'id': self.model}, {'id': 'qwen3.5:4b-q4_K_M'}]}
        upstream = httpx.Response(200, json=data, request=httpx.Request('GET', self.base_url + '/v1/models'))
        with patch('web_api.llm.httpx.get', return_value=upstream) as fetch:
            self.assertEqual(self.client.post(path, json={'base_url': self.base_url}).status_code, 403)
            for address in ('file:///etc/hosts', 'http://user:secret@host/v1', self.base_url + '/other'):
                self.assertEqual(self.post(path, {'base_url': address}).status_code, 400)
            fetch.assert_not_called()
            response = self.post(path, {'base_url': self.base_url + '/v1/'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual([item['id'] for item in response.json()], [self.model, 'qwen3.5:4b-q4_K_M'])
            fetch.assert_called_once_with(self.base_url + '/v1/models', timeout=8, trust_env=False, follow_redirects=False)

    def test_realtime_splits_oversized_prompt_and_checkpoints_only_the_completed_batch(self):
        self.enable()
        cid = self.cid
        transcript = self.service.conversation(cid).folder / 'transcript.txt'
        source = '0123456789' * 1100
        transcript.write_text(f'[2026-01-01 00:00:00] {source}\n', encoding='utf-8')
        base = f'/api/conversations/{cid}/realtime-chat'
        rt = self.service.realtime_chat
        sent = {'actions': [], 'summary': []}
        split = {'actions': [], 'summary': []}

        async def complete(url, model, messages, partial, *, max_tokens=None):
            prompt = messages[-1]['content']
            lane = 'actions' if 'KẾT THÚC DỮ LIỆU' in prompt else 'summary'
            if max_tokens:
                split[lane].append(re.search(r'<part>\n(.*)\n</part>', prompt, re.S)[1])
                return 'Working notes'
            if prompt.startswith('Answer the original request'):
                self.assertEqual(''.join(split[lane]), sent[lane][0])
                return '{"actions":[]}' if lane == 'actions' else 'Summary'
            sent[lane].append(prompt)
            if len(sent[lane]) == 1:
                raise llm.OllamaContextLengthError()
            return '{"actions":[]}' if lane == 'actions' else 'Summary'

        with patch('web_api.llm._ollama_completion', side_effect=complete):
            self.assertEqual(self.post(base + '/start').status_code, 200)
            def done_counts(count):
                history = rt.store.history(cid)
                return all(sum(event['kind'] == lane and event['status'] == 'done' for event in history) == count
                           for lane in sent)
            self.until(lambda: done_counts(1))
            _, cursors = rt.store.settings(cid, rt.defaults(), provider='ollama')
            self.assertEqual([cursor['offset'] for cursor in cursors.values()], [8000, 8000])
            with rt.lock:
                for lane in sent:
                    rt.runtime[cid, lane]['due'] = 0
            self.until(lambda: done_counts(2))
            for chunks in sent.values():
                deltas = [re.search(r'<transcript_moi>\n(.*?)\n</transcript_moi>', prompt, re.S)[1] for prompt in chunks]
                self.assertEqual(deltas, [source[:8000], source[8000:]])
            self.post(base + '/stop')

    def test_ollama_chat_and_summary_keep_the_selected_transcript_for_chunking(self):
        self.enable()
        path = self.service.conversation(self.cid).folder / 'transcript.txt'
        source = 'OLD CAPTION ' + ('old ' * 3000) + 'RECENT CAPTION'
        path.write_text(f'[2026-01-01 00:00:00] {source}\n', encoding='utf-8')
        settings = Settings.load()
        chat = self.service.prepare_request(self.cid, 'chat', {
            'attach_transcript': True, 'max_lines': 0, 'message': 'Keep this question',
        }, settings)['prompt']
        self.assertIn('Keep this question', chat)
        self.assertIn(source, chat)
        summary = self.service.prepare_request(self.cid, 'summary', {
            'attach_transcript': True, 'max_lines': 0,
        }, settings)['prompt']
        self.assertIn(source, summary)

    def test_realtime_ollama_summary_sends_on_size_or_interval(self):
        self.enable()
        cid = self.cid
        base = f'/api/conversations/{cid}/realtime-chat'
        rt = self.service.realtime_chat
        self.assertTrue(self.post(f'/api/conversations/{cid}/capture').is_success)
        summary_started = threading.Event()
        release_summary = threading.Event()
        summaries, suggestions = [], []

        def capture(text):
            self.assertTrue(self.service.on_caption(fixtures.Event('final', text, end_of_utterance=True)))

        def ask(_settings, _target, prompt, _files, _status, **_options):
            delta = re.search(r'<transcript_moi>\n(.*?)\n</transcript_moi>', prompt, re.S)[1]
            if 'KẾT THÚC DỮ LIỆU' in prompt:
                suggestions.append(delta)
                return '{"actions":[]}'
            summaries.append(delta)
            if len(summaries) == 1:
                summary_started.set()
                release_summary.wait(5)
            return 'Summary'

        def done_summaries(count):
            return sum(event['kind'] == 'summary' and event['status'] == 'done'
                       for event in rt.store.history(cid)) == count

        with patch('web_api.realtime_chat.llm.ask', side_effect=ask), patch.object(
            self.service.translations, 'transcript_reaches', wraps=self.service.translations.transcript_reaches,
        ) as probe:
            try:
                self.assertTrue(self.post(base + '/start', {'interval': 60}).is_success)
                self.until(lambda: all(lane['detail'] == 'Chưa có transcript mới' for lane in rt.state(cid)['lanes'].values()))
                first = 'ả' * (llm.OLLAMA_TRANSCRIPT_CHARS - 2)
                capture(first)
                self.until(lambda: probe.called)
                self.assertFalse(summaries)
                capture('B')  # The separator completes the 8,000-character batch.
                self.assertTrue(summary_started.wait(5))
                self.assertEqual(summaries, [first + '\nB'])

                second = 'C' * llm.OLLAMA_TRANSCRIPT_CHARS
                capture(second + 'end')
                self.assertEqual(len(summaries), 1)
                release_summary.set()
                self.until(lambda: done_summaries(2))
                self.assertEqual(summaries, [first + '\nB', second])
                self.assertFalse(suggestions)

                with rt.lock:
                    rt.runtime[cid, 'summary']['due'] = 0
                self.until(lambda: done_summaries(3))
                self.assertEqual(summaries[-1], 'end')
                self.assertFalse(suggestions)
            finally:
                release_summary.set()
                self.post('/api/capture/pause')


class ApiTransportTests(unittest.TestCase):
    def test_ollama_explains_context_400_and_does_not_echo_upstream_content(self):
        settings = Settings(llm_provider='ollama', ollama_base_url=OllamaTests.base_url, ollama_model=OllamaTests.model)
        responses = iter([
            'the prompt is longer than the context length currently available to the model; private text',
            'unexpected error containing private text',
        ])
        def respond(request):
            body = json.loads(request.content)
            self.assertEqual(body['messages'], [{'role': 'user', 'content': 'Keep this question'}])
            return httpx.Response(400, json={'error': {'message': next(responses)}})
        client = httpx.AsyncClient
        with patch('web_api.llm.httpx.AsyncClient', side_effect=lambda **options:
                   client(transport=httpx.MockTransport(respond), **options)):
            with self.assertRaisesRegex(llm.OllamaContextLengthError, 'vượt giới hạn ngữ cảnh'):
                asyncio.run(llm._ollama_completion(settings.ollama_base_url, settings.ollama_model,
                    [{'role': 'user', 'content': 'Keep this question'}], None))
            with self.assertRaisesRegex(ValueError, 'HTTP 400') as error:
                llm.ask(settings, settings.llm_target(), 'Keep this question', [], lambda _: None)
        self.assertNotIn('private text', str(error.exception))

    def test_ollama_adapts_chunk_size_and_streams_only_the_combined_answer(self):
        settings = Settings(llm_provider='ollama', ollama_base_url=OllamaTests.base_url, ollama_model=OllamaTests.model)
        history = [{'role': 'user', 'content': 'Câu hỏi cũ'}, {'role': 'assistant', 'content': 'Trả lời cũ'}]
        prompt = 'A' * 6500 + '\n' + 'B' * 3500
        task = 'List the two subjects in chronological order.'
        source = '\n\n'.join(f"[{item['role']}]\n{item['content']}" for item in [*history, {'role': 'user', 'content': prompt}])
        accepted, updates, status = [], [], []
        rejected = 0

        def respond(request):
            nonlocal rejected
            payload = json.loads(request.content)
            body = payload['messages'][-1]['content']
            if 'max_tokens' in payload:
                self.assertEqual(payload['messages'][0]['role'], 'system')
                piece = re.search(r'<part>\n(.*)\n</part>', body, re.S)[1]
                self.assertIn(task, body)
                if len(piece) > 3000:
                    rejected += 1
                    return httpx.Response(400, json={'error': {'message': 'longer than the context length'}})
                accepted.append(piece)
                answer = f'Notes {len(accepted)}'
            elif body == prompt:
                self.assertEqual(payload['messages'][:-1], history)
                rejected += 1
                return httpx.Response(400, json={'error': {'message': 'longer than the context length'}})
            else:
                self.assertIn(task, body)
                self.assertIn('\n\n'.join(f'Notes {i}' for i in range(1, len(accepted) + 1)), body)
                answer = 'Combined answer'
            event = json.dumps({'choices': [{'delta': {'content': answer}}]})
            return httpx.Response(200, text=f'data: {event}\n\ndata: [DONE]\n\n')

        client = httpx.AsyncClient
        with patch('web_api.llm.httpx.AsyncClient', side_effect=lambda **options:
                   client(transport=httpx.MockTransport(respond), **options)):
            answer = llm.ask(settings, settings.llm_target(), prompt, [], status.append, history=history,
                             ollama_task=task, on_partial=updates.append)
        self.assertEqual(rejected, 2)
        self.assertEqual(''.join(accepted), source)
        self.assertEqual(answer, 'Combined answer')
        self.assertEqual(updates, [answer])
        self.assertTrue(any('từng phần' in step for step in status))

    def test_ollama_splits_long_input_before_sending_and_can_stop_between_parts(self):
        from threading import Event

        settings = Settings(llm_provider='ollama', ollama_base_url=OllamaTests.base_url, ollama_model=OllamaTests.model)
        prompt = 'x' * (llm.OLLAMA_DIRECT_CHARS + 1)
        cancel = Event()

        async def complete(url, model, messages, on_partial, *, max_tokens=None):
            self.assertEqual(max_tokens, 512)
            self.assertLess(len(messages[-1]['content']), len(prompt))
            cancel.set()
            return 'First notes'

        with patch('web_api.llm._ollama_completion', side_effect=complete) as ask:
            with self.assertRaises(llm.chatgpt.ChatGPTCancelled):
                llm.ask(settings, settings.llm_target(), prompt, [], lambda _: None, cancel_event=cancel)
            self.assertEqual(ask.await_count, 1)

    def test_ollama_stream_uses_lan_without_api_key_and_replays_history(self):
        model = OllamaTests.model
        settings = Settings(llm_provider='ollama', ollama_base_url=OllamaTests.base_url, ollama_model=model)
        history = [{'role': 'user', 'content': 'Câu hỏi trước'}, {'role': 'assistant', 'content': 'Câu trả lời trước'}]

        def respond(request):
            self.assertEqual(str(request.url), OllamaTests.base_url + '/v1/chat/completions')
            self.assertNotIn('authorization', request.headers)
            self.assertEqual(json.loads(request.content), {
                'model': model, 'stream': True, 'reasoning_effort': 'none',
                'messages': [*history, {'role': 'user', 'content': 'Tiếp tục'}],
            })
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Đã trả lời"}}]}\n\ndata: [DONE]\n\n')

        client = httpx.AsyncClient
        with patch('web_api.llm.httpx.AsyncClient', side_effect=lambda **options:
                   client(transport=httpx.MockTransport(respond), **options)):
            result = llm.ask(settings, settings.llm_target(), 'Tiếp tục', [], lambda _: None, history=history)
        self.assertEqual(result, 'Đã trả lời')

    def test_streaming_transport_sends_the_selected_model_and_plain_text(self):
        def respond(request):
            self.assertEqual(str(request.url), llm.API_URL + '/chat/completions')
            self.assertEqual(request.headers['authorization'], 'Bearer dummy-key')
            self.assertEqual(json.loads(request.content), {
                'model': DEFAULT_OPENROUTER_MODEL, 'stream': True,
                'messages': [{'role': 'user', 'content': 'Plain text'}],
            })
            return httpx.Response(200, text=': keepalive\n\ndata: {"choices":[{"delta":{"content":"Answer"}}]}\n\ndata: [DONE]\n\n')

        client = httpx.AsyncClient
        with patch('web_api.llm.httpx.AsyncClient', side_effect=lambda **options:
                   client(transport=httpx.MockTransport(respond), **options)):
            answer = asyncio.run(llm._completion('dummy-key', DEFAULT_OPENROUTER_MODEL,
                [{'role': 'user', 'content': 'Plain text'}], None))
        self.assertEqual(answer, 'Answer')

    def test_cloudflare_streaming_sends_selected_model_with_local_credentials(self):
        account = CloudflareTests.account['cloudflare_account_id']
        model = CloudflareTests.model
        partials = []

        def respond(request):
            self.assertEqual(str(request.url), f'{llm.CLOUDFLARE_URL}/{account}/ai/v1/chat/completions')
            self.assertEqual(request.headers['authorization'], 'Bearer dummy-key')
            self.assertEqual(json.loads(request.content), {
                'model': model, 'stream': True,
                'messages': [{'role': 'user', 'content': 'Plain text'}],
            })
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Answer"}}]}\n\ndata: [DONE]\n\n')

        client = httpx.AsyncClient
        settings = Settings(llm_provider='cloudflare', cloudflare_api_key='dummy-key', cloudflare_account_id=account,
                            cloudflare_model=model)
        with patch('web_api.llm.httpx.AsyncClient', side_effect=lambda **options:
                   client(transport=httpx.MockTransport(respond), **options)):
            answer = llm.ask(settings, settings.llm_target(), 'Plain text', [], lambda _: None, on_partial=partials.append)
        self.assertEqual(answer, 'Answer')
        self.assertEqual(partials, ['Answer'])

    def test_groq_streaming_sends_gpt_oss_and_uses_only_visible_answer(self):
        model = GroqTests.model

        def respond(request):
            self.assertEqual(str(request.url), 'https://api.groq.com/openai/v1/chat/completions')
            self.assertEqual(request.headers['authorization'], 'Bearer dummy-key')
            self.assertEqual(json.loads(request.content), {
                'model': model, 'stream': True,
                'messages': [{'role': 'user', 'content': 'Plain text'}],
            })
            return httpx.Response(200, text=(
                'data: {"choices":[{"delta":{"reasoning":"Internal reasoning"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"Answer"}}]}\n\n'
                'data: [DONE]\n\n'
            ))

        client = httpx.AsyncClient
        settings = Settings(llm_provider='groq', groq_api_key='dummy-key', groq_model=model)
        partials = []
        with patch('web_api.llm.httpx.AsyncClient', side_effect=lambda **options:
                   client(transport=httpx.MockTransport(respond), **options)):
            answer = llm.ask(settings, settings.llm_target(), 'Plain text', [], lambda _: None, on_partial=partials.append)
        self.assertEqual(answer, 'Answer')
        self.assertEqual(partials, ['Answer'])
