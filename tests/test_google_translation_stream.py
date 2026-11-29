import unittest

from starlette.websockets import WebSocketDisconnect

import test_web_api as fixtures
from caption.translation import Config
from caption.settings import Settings


class GoogleTranslationStreamTests(unittest.TestCase):
    setUp = fixtures.WebApiTests.setUp
    tearDown = fixtures.WebApiTests.tearDown
    post = fixtures.WebApiTests.post

    def test_push_rewrites_and_reconnect_reads_latest_persisted_snapshot(self):
        self.client.patch('/api/settings', headers=self.headers, json={'translation_engine': 'google_web'})
        config = Config.from_settings(Settings.load())
        store = self.service.translations
        store.append_google(self.cid, config, 'Earlier source', 'Earlier translation.', 'earlier')
        url = f'/api/conversations/{self.cid}/translation-stream'
        with self.client.websocket_connect(url, headers={'origin': 'http://testserver'}) as socket:
            self.assertEqual(socket.receive_json()['reading']['segments'][0]['text'], 'Earlier translation.')
            for text in ['Initial words', 'A completely different sentence', 'Short', '']:
                store.append_google(self.cid, config, 'Source', text, 'current')
                self.service.worker.on_google_update(self.cid, config)
                frame = socket.receive_json()
                self.assertEqual(frame['conversation_id'], self.cid)
                self.assertEqual([s['text'] for s in frame['reading']['segments']], ['Earlier translation.', text])
        self.assertFalse(self.service.translation_updates.listeners)
        store.append_google(self.cid, config, 'Source', 'Saved while disconnected', 'current')
        with self.client.websocket_connect(url, headers={'origin': 'http://testserver'}) as socket:
            self.assertEqual(socket.receive_json()['reading']['segments'][-1]['text'], 'Saved while disconnected')

    def test_foreign_or_missing_origin_cannot_read_translations(self):
        for headers in [{}, {'origin': 'https://example.com'}, {'origin': 'http://testserver.evil'}]:
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(f'/api/conversations/{self.cid}/translation-stream', headers=headers):
                    self.fail('Should reject foreign origins')

    def test_conversation_languages_are_isolated_and_select_the_stream_snapshot(self):
        self.client.patch('/api/settings', headers=self.headers, json={'translation_engine': 'google_web'})
        other = self.post('/api/conversations', {'title': 'Keep existing pair'}).json()['id']
        url = f'/api/conversations/{self.cid}'
        other_url = f'/api/conversations/{other}'

        def languages(path):
            return self.client.get(path).json()['translation_languages']

        old_pair = languages(url)
        new_pair = {'source': 'zh', 'target': 'ja'}
        config = self.service.translation_config(self.cid)
        self.service.translations.append_google(self.cid, config, 'Source', 'Old pair', 'earlier')
        with self.client.websocket_connect(url + '/translation-stream', headers={'origin': 'http://testserver'}) as socket:
            self.assertEqual(socket.receive_json()['reading']['segments'][0]['text'], 'Old pair')
            response = self.client.put(url + '/translation-languages', headers=self.headers, json=new_pair)
            self.assertEqual(response.status_code, 200, response.text)
            frame = socket.receive_json()
            self.assertEqual((frame['source'], frame['target']), ('zh', 'ja'))
            self.assertFalse(frame['reading']['segments'])
        self.assertEqual(languages(url), new_pair)
        self.assertEqual(languages(other_url), old_pair)
        created = self.post('/api/conversations', {'title': 'Inherit saved pair'}).json()['id']
        self.assertEqual(languages(f'/api/conversations/{created}'), new_pair)
        settings = Settings.load()
        self.assertEqual((settings.translation_source, settings.translation_target), (old_pair['source'], old_pair['target']))
        invalid = self.client.put(url + '/translation-languages', headers=self.headers, json={'source':'ja', 'target':'ja'})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(languages(url), new_pair)
        self.assertEqual(self.service.translations.reading(self.cid, config)['segments'][0]['text'], 'Old pair')
