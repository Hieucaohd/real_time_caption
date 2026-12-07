import json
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
