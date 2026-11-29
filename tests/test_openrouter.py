"""OpenRouter routing, text contexts and local key handling."""
import asyncio
import json
import time
import unittest
from unittest.mock import patch

import httpx
import test_web_api as fixtures
from caption.settings import DEFAULT_OPENROUTER_MODEL, Settings
from web_api import llm


class OpenRouterTests(unittest.TestCase):
    setUp = fixtures.WebApiTests.setUp
    tearDown = fixtures.WebApiTests.tearDown
    post = fixtures.WebApiTests.post
    wait_job = fixtures.WebApiTests.wait_job

    def enable(self):
        saved = self.client.patch('/api/settings', headers=self.headers, json={
            'llm_provider': 'openrouter', 'openrouter_api_key': 'dummy-key',
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(saved.json()['openrouter_key_saved'])
        self.assertNotIn('openrouter_api_key', saved.json())
        self.assertNotIn('dummy-key', self.client.get('/api/bootstrap').text)
        invalid = self.client.patch('/api/settings', headers=self.headers, json={
            'llm_provider': 123, 'openrouter_api_key': 'invalid-input-secret',
        })
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn('invalid-input-secret', invalid.text)
        settings = Settings.load()
        self.assertEqual(settings.openrouter_api_key, 'dummy-key')
        settings.chatgpt_login_status = 'signed_out'
        settings.save()

    def until(self, get):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if result := get():
                return result
            time.sleep(.02)
        self.fail('OpenRouter worker did not finish')

    def test_three_jobs_and_research_use_only_text_and_save_answers(self):
        self.enable()
        base = f'/api/conversations/{self.cid}'
        transcript = self.service.conversation(self.cid).folder / 'transcript.txt'
        transcript.write_text('[2026-01-01 00:00:00] A text-only transcript.\n', encoding='utf-8')
        received = []

        async def complete(key, model, messages, partial):
            self.assertEqual((key, model), ('dummy-key', DEFAULT_OPENROUTER_MODEL))
            self.assertTrue(all(isinstance(item['content'], str) for item in messages))
            prompt = messages[-1]['content']
            received.append(prompt)
            if 'ecosystem' in prompt:
                return '[{"word":"ecosystem","translation":"hệ sinh thái"}]'
            return '**Text answer**'

        with patch('web_api.llm._completion', side_effect=complete), patch(
                'caption.chatgpt.ask', side_effect=AssertionError('OpenRouter must not use Chrome')):
            for kind, message in [('chat', 'Question'), ('summary', ''), ('vocab', 'ecosystem')]:
                job = self.post(base + '/jobs', {'kind': kind, 'message': message, 'screenshot': True, 'new_chat': True})
                self.assertEqual(job.status_code, 200, job.text)
                result = self.wait_job(job.json()['id'])
                self.assertEqual(result['status'], 'done', result['error'])
            self.assertIn('A text-only transcript', received[1])
            chat = next(m for m in self.service.store.messages(self.cid) if m.kind == 'chat' and m.role == 'bot')
            self.assertEqual(chat.header, 'OpenRouter · ' + DEFAULT_OPENROUTER_MODEL)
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
            self.assertEqual(node['config']['llm']['model'], DEFAULT_OPENROUTER_MODEL)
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
            self.assertTrue(all(item['config']['llm']['provider'] == 'openrouter' for item in imported))

    def test_realtime_uses_two_text_lanes_without_opening_chrome(self):
        self.enable()
        base = f'/api/conversations/{self.cid}/realtime-chat'
        transcript = self.service.conversation(self.cid).folder / 'transcript.txt'
        transcript.write_text('[2026-01-01 00:00:00] Realtime transcript.\n', encoding='utf-8')
        rt = self.service.realtime_chat

        async def complete(key, model, messages, partial):
            prompt = messages[-1]['content']
            self.assertIn('Realtime transcript.', prompt)
            if 'KẾT THÚC DỮ LIỆU' in prompt:
                return '{"actions":[{"label":"Explain","prompt":"Explain this"}]}'
            return 'Realtime answer'

        with patch('web_api.llm._completion', side_effect=complete), patch(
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
        self.assertTrue(rt.store.settings(self.cid, rt.defaults(), provider='openrouter')[1]['actions'])


class OpenRouterTransportTests(unittest.TestCase):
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
