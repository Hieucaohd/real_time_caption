import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
from fastapi.testclient import TestClient

from caption.translation import Config
from web_api.lan_shares import LanShares, is_lan_address
import test_web_api as fixtures


class LanShareTests(unittest.TestCase):
    setUp = fixtures.WebApiTests.setUp
    tearDown = fixtures.WebApiTests.tearDown
    post = fixtures.WebApiTests.post

    def prepare(self):
        manager = self.client.app.state.lan_shares
        manager.port = 0
        manager.assets = self.root / 'reader'
        manager.assets.mkdir()
        (manager.assets / 'index.html').write_text('<title>Shared reader</title>', encoding='utf-8')
        network = patch('web_api.lan_shares.lan_addresses', return_value=['127.0.0.1'])
        network.start()
        self.addCleanup(network.stop)
        return manager

    def test_share_reads_only_its_conversation_and_observes_changes(self):
        manager = self.prepare()
        path = f'/api/conversations/{self.cid}/lan-share'
        self.assertEqual(self.client.get(path).json()['share'], None)
        self.assertEqual(self.client.post(path, json={'host': '127.0.0.1'}).status_code, 403)
        self.assertEqual(self.post(path, {'host': '8.8.8.8'}).status_code, 400)
        started = self.post(path, {'host': '127.0.0.1'})
        self.assertEqual(started.status_code, 200, started.text)
        share = started.json()['share']
        self.assertTrue(share['qr'].startswith('data:image/png;base64,'))
        self.assertAlmostEqual(share['expires_at'] - time.time(), 86400, delta=5)
        self.assertEqual(self.client.get(path).json()['share']['url'], share['url'])

        store = self.service.store
        folder = store.get(self.cid).folder
        attachment = folder / 'note.html'
        attachment.write_text('<script>alert(1)</script>', encoding='utf-8')
        outside = self.root / 'outside.txt'
        outside.write_text('outside', encoding='utf-8')
        transcript = folder / 'transcript.txt'
        transcript.write_text('[2026-01-01 00:00:00] First caption\n', encoding='utf-8')
        question = store.add_message(self.cid, 'user', 'You', 'Visible question', files=(attachment, outside))
        message = store.add_message(self.cid, 'bot', 'ChatGPT', '**Visible answer**')
        node = self.service.research.store.import_answer(self.cid, message)
        store.add_message(self.cid, 'bot', 'Summary', 'A summary', kind='summary')
        store.add_message(self.cid, 'bot', 'Vocabulary', json.dumps([{'word':'energy', 'translation':'năng lượng'}]), kind='vocab')
        realtime = self.service.realtime_chat.store
        event = realtime.create(self.cid, 'summary')
        realtime.update(event, 'done', 'Realtime summary')
        line = self.service.translations.line(self.cid, 'transcript.txt:0', 'now', 'First caption')
        config = Config(engine='chrome', source='en', target='vi')
        self.service.translations.finish(self.service.translations.begin(line, config), 'done', 'Bản dịch đã lưu')

        other = store.create('Windows Live Captions', 'Unshared conversation')
        other_file = other.folder / 'private.txt'
        other_file.write_text('Other file', encoding='utf-8')
        other_message = store.add_message(other.id, 'user', 'You', 'Other question', files=(other_file,))
        url = urlsplit(share['url'])
        token_path = url.path
        viewer = TestClient(manager.reader, base_url=f'http://{url.netloc}', client=('192.168.1.3', 54321))
        self.assertEqual(viewer.get(token_path).status_code, 200)
        self.assertEqual(viewer.get('/api/bootstrap').status_code, 404)
        self.assertEqual(viewer.get('/assets/main.js').status_code, 404)
        self.assertEqual(viewer.get('/openapi.json').status_code, 404)
        self.assertEqual(viewer.post(token_path + '/content/chat').status_code, 405)
        self.assertEqual(viewer.get('/s/' + 'X' * 43 + '/content/chat').status_code, 404)
        public = TestClient(manager.reader, base_url=f'http://{url.netloc}', client=('8.8.8.8', 54321))
        self.assertEqual(public.get(token_path + '/content/chat', headers={'X-Forwarded-For':'192.168.1.3'}).status_code, 403)

        for section, text in {'chat': 'Visible answer', 'research': 'Visible question', 'summary': 'A summary',
                              'translation': 'Bản dịch đã lưu', 'vocab': 'năng lượng', 'realtime': 'Realtime summary'}.items():
            response = viewer.get(f'{token_path}/content/{section}')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn(text, response.text)
            self.assertNotIn('Other question', response.text)
            self.assertNotIn('conversation_id', response.json())
        file_url = f'{token_path}/files/message/{question}/0'
        file_response = viewer.get(file_url)
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(file_response.headers['content-type'], 'application/octet-stream')
        self.assertTrue(file_response.headers['content-disposition'].startswith('attachment;'))
        self.assertEqual(viewer.get(f'{token_path}/files/message/{question}/1').status_code, 404)
        self.assertEqual(viewer.get(f'{token_path}/files/message/{other_message}/0').status_code, 404)
        self.assertEqual(viewer.get(f"{token_path}/files/node/{node['id']}/0").status_code, 200)
        self.assertEqual(viewer.get(f"{token_path}/files/node/{node['id']}/1").status_code, 404)
        self.service.research.store.set_hidden(self.cid, node['id'], True)
        self.assertEqual(viewer.get(token_path + '/content/research').json()['data'], [])
        self.assertEqual(viewer.get(f"{token_path}/files/node/{node['id']}/0").status_code, 404)

        content = token_path + '/content/transcript'
        before = viewer.get(content)
        self.assertIn('First caption', before.text)
        self.assertEqual(before.headers['cache-control'], 'no-store')
        self.assertEqual(before.headers['referrer-policy'], 'no-referrer')
        cached = {'If-None-Match': before.headers['etag']}
        self.assertEqual(viewer.get(content, headers=cached).status_code, 304)
        with transcript.open('a', encoding='utf-8') as stream:
            stream.write('[2026-01-01 00:00:01] Next caption\n')
        self.assertIn('Next caption', viewer.get(content, headers=cached).text)
        replaced = self.post(path, {'host': '127.0.0.1'}).json()['share']['url']
        replacement_content = urlsplit(replaced).path + '/content/transcript'
        self.assertNotEqual(replaced, share['url'])
        self.assertEqual(viewer.get(content).status_code, 404)
        self.assertEqual(viewer.get(replacement_content).status_code, 200)
        self.assertEqual(self.client.delete(path, headers=self.headers).status_code, 204)
        self.assertEqual(viewer.get(content, headers=cached).status_code, 404)
        self.assertEqual(viewer.get(replacement_content).status_code, 404)
        self.assertEqual(viewer.get(file_url).status_code, 404)

    def test_link_survives_restart_and_expires(self):
        manager = self.prepare()
        self.assertTrue(all(map(is_lan_address, ('10.1.0.5', '192.168.1.2', '172.31.0.1'))))
        self.assertFalse(is_lan_address('127.0.0.1'))
        url = self.post(f'/api/conversations/{self.cid}/lan-share', {'host': '127.0.0.1'}).json()['share']['url']
        self.assertEqual(httpx.get(url, timeout=4, trust_env=False).status_code, 403)
        manager.close()

        resumed = LanShares(self.service, manager.assets, port=urlsplit(url).port)
        self.addCleanup(resumed.close)
        with patch('web_api.share_reader.is_lan_address', side_effect=lambda host: host == '127.0.0.1'):
            resumed.resume()
            self.assertEqual(resumed.status(self.cid)['share']['url'], url)
            self.assertEqual(httpx.get(url + '/content/transcript', timeout=4, trust_env=False).status_code, 200)
            with self.service.store._connect() as db:
                db.execute('UPDATE lan_conversation_shares SET expires_at=? WHERE conversation_id=?', (time.time() - 1, self.cid))
            self.assertEqual(httpx.get(url + '/content/transcript', timeout=4, trust_env=False).status_code, 404)

    def test_interactive_access_and_host_priority(self):
        manager = self.prepare()
        path = f'/api/conversations/{self.cid}/lan-share'
        read = urlsplit(self.post(path, {'host': '127.0.0.1'}).json()['share']['url'])
        interact = urlsplit(self.post(path + '?mode=interactive', {'host': '127.0.0.1'}).json()['share']['url'])
        self.assertNotEqual(read.path, interact.path)
        viewer = TestClient(manager.reader, base_url=f'http://{read.netloc}', client=('192.168.1.3', 54321))
        origin = {'X-RTC-Share': 'web', 'Origin': f'http://{read.netloc}'}
        self.assertEqual(viewer.post(read.path + '/device', headers=origin, json={'name': 'Phone'}).status_code, 403)
        self.assertEqual(viewer.post(interact.path + '/device', json={'name': 'Phone'}).status_code, 403)
        registered = viewer.post(interact.path + '/device', headers=origin, json={'name': 'Phone'})
        self.assertEqual(registered.status_code, 201, registered.text)
        device = registered.json()
        secret = {'X-RTC-Device': device['secret']}
        headers = {**origin, **secret}
        actions = interact.path + '/actions'
        self.assertEqual(viewer.post(actions, headers=headers, json={'kind':'chat', 'message':'pending'}).status_code, 403)
        self.assertEqual(viewer.get(interact.path + '/content/chat').json()['mode'], 'interactive')
        pending, = self.client.get(path + '/devices').json()
        self.assertEqual(pending['code'], device['code'])
        self.assertNotIn('secret', pending)
        approval = path + '/devices/' + pending['id']
        self.assertEqual(self.client.put(approval, json={'approved': True}).status_code, 403)
        self.assertEqual(self.client.put(approval, headers=self.headers, json={'approved': True}).status_code, 200)
        self.assertEqual(viewer.post(actions, headers={**headers, 'Origin':'http://example.test'},
                                     json={'kind':'chat','message':'foreign'}).status_code, 403)
        self.assertEqual(viewer.post(actions, headers=headers,
                                     json={'kind':'chat','message':'arbitrary','selected_tab':'other'}).status_code, 422)

        saved = self.service.store.add_message(self.cid, 'bot', 'ChatGPT', 'Parent answer',
            response_conversation_url='https://chatgpt.com/c/example', response_position=2)
        fixture_transcript = self.service.conversation(self.cid).folder / 'transcript.txt'
        fixture_transcript.write_text('[2026-12-08 00:00:00] Material to summarize\n', encoding='utf-8')
        parent = self.service.research.store.import_answer(self.cid, saved)['id']
        manual = {'question': 'Host question', 'answer': '**Manually saved answer**'}
        response = self.post(f'/api/conversations/{self.cid}/research/{parent}/manual-child', manual)
        self.assertEqual(response.status_code, 201, response.text)
        for link in (read, interact):
            shared = viewer.get(link.path + '/content/research')
            self.assertEqual(shared.status_code, 200, shared.text)
            self.assertIn(manual['answer'], shared.text)
        self.assertEqual(viewer.post(actions, headers=headers, json={
            'kind': 'manual-child', 'target_id': parent, 'message': manual['question'],
        }).status_code, 422)
        foreign = self.service.store.create('Windows Live Captions', 'Another lesson').id
        foreign_message = self.service.store.add_message(foreign, 'bot', 'ChatGPT', 'Foreign answer',
            response_conversation_url='https://chatgpt.com/c/foreign', response_position=1)
        self.assertEqual(viewer.post(actions, headers=headers, json={'kind':'open-chatgpt',
            'source':'message', 'target_id':str(foreign_message)}).status_code, 400)
        self.assertEqual(viewer.post(actions, headers=headers, json={'kind':'research',
            'target_id':'missing', 'message':'Another answer'}).status_code, 404)

        started, release = threading.Event(), threading.Event()
        order = []

        def ask(_settings, _target, prompt, attachments, _status, **options):
            if 'Material to summarize' in prompt:
                self.assertFalse(attachments)
                return 'Saved summary'
            if 'resonance' in prompt:
                self.assertTrue(options['tab_name'].endswith('-vocab'))
                return '[{"word":"resonance","translation":"Cộng hưởng"}]'
            label = next(label for label in ('first guest', 'second guest', 'owner first', 'guest branch') if label in prompt)
            order.append(label)
            if label == 'first guest':
                self.assertFalse(attachments)
                self.assertIsNone(options['selected_tab'])
                self.assertTrue(options['tab_name'].startswith('real-time-caption-lan-'))
                started.set()
                self.assertTrue(release.wait(8))
            return 'Saved answer'

        def submit(body):
            response = viewer.post(actions, headers=headers, json=body)
            self.assertEqual(response.status_code, 202, response.text)
            return response.json()['id']

        def wait_for(task_id, expected='done'):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                status = viewer.get(interact.path + '/device', headers=secret).json()['tasks']
                task = next(item for item in status if item['id'] == task_id)
                if task['status'] == expected:
                    return task
                if task['status'] in ('error', 'cancelled', 'interrupted'):
                    self.fail(task)
                time.sleep(.1)
            self.fail(f'Timed out waiting for {task_id}: {status}')

        with patch('web_api.service.llm.ask', side_effect=ask), patch('caption.chatgpt_navigation.open_response') as opened:
            try:
                first = submit({'kind':'chat', 'message':'first guest'})
                self.assertTrue(started.wait(5))
                second = submit({'kind':'chat', 'message':'second guest'})
                owner = self.post(f'/api/conversations/{self.cid}/jobs', {'kind':'chat', 'message':'owner first',
                    'selected_tab':'host-tab', 'new_chat':False, 'screenshot':False})
                self.assertEqual(owner.status_code, 200, owner.text)
                self.assertEqual(owner.json()['status'], 'queued')
                release.set()
                wait_for(first)
                wait_for(second)
                self.assertEqual(order, ['first guest', 'owner first', 'second guest'])
                branch = submit({'kind':'research', 'target_id':parent, 'message':'guest branch'})
                wait_for(branch)
                children = self.service.research.store.list(self.cid)
                self.assertTrue(any(node['parent_id'] == parent and node['answer'] == 'Saved answer' for node in children))
                navigation = submit({'kind':'open-chatgpt', 'source':'message', 'target_id':str(saved)})
                wait_for(navigation)
                opened.assert_called_once_with('https://chatgpt.com/c/example', 2)
                wait_for(submit({'kind':'summary'}))
                self.assertIn('Saved summary', viewer.get(interact.path + '/content/summary').text)
                wait_for(submit({'kind':'vocab', 'message':'resonance', 'sentence':'This is an example of resonance.'}))
                self.assertIn('Cộng hưởng', viewer.get(interact.path + '/content/vocab').text)
            finally:
                release.set()

        guests = [m for m in self.service.store.messages(self.cid) if m.role == 'user' and m.kind == 'chat' and m.header == 'Khách LAN']
        self.assertEqual([m.content for m in guests], ['first guest', 'second guest'])
        with patch('web_api.service.llm.ask') as unexpected:
            with self.service.lock:
                self.service.busy = True
            try:
                waiting = submit({'kind':'chat', 'message':'revoke while queued'})
                self.assertEqual(self.client.put(approval, headers=self.headers, json={'approved': False}).status_code, 200)
            finally:
                with self.service.lock:
                    self.service.busy = False
            wait_for(waiting, 'cancelled')
            unexpected.assert_not_called()
        self.assertEqual(viewer.get(interact.path + '/device', headers=secret).json()['status'], 'revoked')
        self.assertEqual(viewer.post(actions, headers=headers, json={'kind':'summary'}).status_code, 403)
        self.assertEqual(self.client.delete(path + '?mode=interactive', headers=self.headers).status_code, 204)
        self.assertEqual(viewer.get(interact.path + '/content/chat').status_code, 404)
        self.assertEqual(viewer.get(read.path + '/content/chat').status_code, 200)
