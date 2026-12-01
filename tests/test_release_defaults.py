"""Release defaults, saved overrides, and bundle/data separation."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from caption import defaults, paths, settings
import test_web_api as fixtures


class ReleaseDefaultsTests(unittest.TestCase):
    post = fixtures.WebApiTests.post

    def setUp(self):
        fixtures.WebApiTests.setUp(self)
        self.bundle = self.root / 'bundle'
        (self.bundle / 'config').mkdir(parents=True)
        self.document = json.loads((paths.BUNDLE_DIR / 'config/defaults.json').read_text(encoding='utf-8'))
        self.override = patch.object(paths, 'BUNDLE_DIR', self.bundle)
        self.override.start()
        self.write()

    def tearDown(self):
        fixtures.WebApiTests.tearDown(self)
        self.override.stop()
        defaults._load.cache_clear()

    def write(self):
        (self.bundle / 'config/defaults.json').write_text(json.dumps(self.document), encoding='utf-8')
        defaults.check()

    def test_new_settings_use_bundle_and_explicit_constructor_values_win(self):
        self.document['settings'].update(chat_chatgpt_power=2, summary_max_lines=17, translation_engine='chrome')
        self.write()
        settings.SETTINGS_PATH.unlink()
        new = settings.Settings.load()
        self.assertEqual((new.chat_chatgpt_power, new.summary_max_lines, new.translation_engine), (2,17,'chrome'))
        self.assertEqual(settings.Settings(chat_chatgpt_power=0).chat_chatgpt_power, 0)
        # An empty/partial old settings file must not replace release values
        # with hardcoded legacy migration fallbacks.
        settings.SETTINGS_PATH.write_text('{"chat_screenshot":false}', encoding='utf-8')
        self.assertEqual(settings.Settings.load().summary_max_lines, 17)
        self.assertFalse(settings.Settings.load().chat_screenshot)
        new.chat_chatgpt_power = 1
        new.save()
        self.document['settings']['chat_chatgpt_power'] = 0
        self.write()
        self.assertEqual(settings.Settings.load().chat_chatgpt_power, 1)

    def test_legacy_release_defaults_use_opt_in_vocabulary_settings(self):
        del self.document['settings']['vocab_new_chat']
        del self.document['settings']['vocab_save_voca']
        self.write()
        current = settings.Settings.load()
        self.assertFalse(current.vocab_new_chat)
        self.assertFalse(current.vocab_save_voca)

    def test_release_tab_provider_settings_apply_and_can_be_reset_to_general_settings(self):
        self.document['settings'].update(llm_provider='chatgpt',
            ollama_base_url='http://ollama.test:11434', cloudflare_account_id='a' * 32,
            llm_tab_overrides={'chat': None, 'summary': {'provider': 'ollama', 'model': 'custom:4b'},
                               'vocab': {'provider': 'cloudflare'}})
        self.write()
        settings.SETTINGS_PATH.unlink()
        public = self.client.get('/api/bootstrap').json()['settings']
        self.assertEqual(public['ollama_base_url'], 'http://ollama.test:11434/v1')
        self.assertEqual(public['cloudflare_account_id'], 'a' * 32)
        self.assertEqual(public['llm_tab_targets']['summary'], {'provider': 'ollama', 'model': 'custom:4b', 'allowed': True})
        self.assertEqual(public['llm_tab_targets']['vocab']['model'], public['cloudflare_model'])
        self.assertFalse(public['llm_tab_targets']['vocab']['allowed'])
        self.assertEqual(public['llm_tab_targets']['chat']['provider'], 'chatgpt')
        response = self.client.put('/api/settings/llm-tabs/summary', headers=self.headers, json={'provider': ''})
        self.assertEqual(response.status_code, 200, response.text)
        saved = settings.Settings.load()
        self.assertEqual(saved.for_llm_tab('summary').llm_provider, 'chatgpt')
        self.assertEqual(saved.for_llm_tab('vocab').llm_provider, 'cloudflare')

    def test_legacy_config_without_the_added_fields_still_loads(self):
        for key in ('llm_tab_overrides', 'ollama_base_url', 'cloudflare_account_id', 'transcript_export_max_lines'):
            del self.document['settings'][key]
        del self.document['research']['batch_questions']
        for key in ('research_show_hidden', 'research_view'):
            del self.document['web'][key]
        self.write()
        self.assertEqual(defaults.get('settings', 'llm_tab_overrides'), {})
        self.assertEqual(defaults.get('settings', 'transcript_export_max_lines'), 0)
        self.assertFalse(defaults.get('research', 'batch_questions'))
        self.assertEqual(defaults.get('web', 'research_view'), 'split')

    def test_database_preferences_and_realtime_configs_override_release_defaults(self):
        self.document['web'].update(theme='dark', initial_tab='realtime')
        self.document['livecaptions'].update(microphone=True, language='English (United States)')
        self.document['realtime_chat'].update(interval=45, chat_auto_scroll=False, summary_auto_scroll=True,
                                              power=0, reply_power=1, summary_power=2,
                                              actions_template_name='Gợi ý họp', actions_prompt='Return actions JSON')
        self.document['research'].update(ancestor_depth=3, screenshot=True, tab_mode='branch', batch_questions=True)
        self.write()
        boot = self.client.get('/api/bootstrap').json()
        self.assertEqual(boot['settings']['web_theme'], 'dark')
        self.assertEqual(boot['ui_defaults']['initial_tab'], 'realtime')
        self.assertTrue(self.service.store.livecaptions_preferences()['microphone'])
        self.service.store.save_web_theme('light')
        self.service.store.save_livecaptions_preferences({'microphone':False,'language':''})
        self.assertEqual(self.service.store.web_theme(), 'light')
        self.assertFalse(self.service.store.livecaptions_preferences()['microphone'])
        base = f'/api/conversations/{self.cid}/realtime-chat'
        rt = self.client.get(base).json()
        self.assertEqual((rt['config']['interval'], rt['config']['power'], rt['config']['reply_power'],
                          rt['config']['summary_power']), (45, 0, 1, 2))
        self.assertFalse(rt['config']['chat_auto_scroll'])
        self.assertTrue(rt['config']['summary_auto_scroll'])
        # API model defaults must not overwrite omitted release values.
        response = self.client.put(base + '/settings', headers=self.headers, json={'interval':60})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['power'], 0)
        self.document['realtime_chat'].update(interval=90, power=1)
        self.write()
        self.assertEqual(self.client.get(base).json()['config']['interval'], 60)
        self.assertEqual(self.client.get(base).json()['config']['power'], 0)
        self.assertEqual(self.client.get('/api/realtime-prompts').json()['actions'][0],
                         {'name': '', 'label': 'Gợi ý họp', 'text': 'Return actions JSON'})
        store = self.service.research.store
        self.assertEqual(store.defaults()['ancestor_depth'], 3)
        self.assertTrue(store.defaults()['batch_questions'])
        store.save_defaults({'ancestor_depth':1, 'screenshot':False, 'batch_questions': False})
        self.assertEqual(store.defaults()['ancestor_depth'], 1)
        self.assertFalse(store.defaults()['screenshot'])
        self.assertFalse(store.defaults()['batch_questions'])

    def test_legacy_release_defaults_keep_realtime_auto_scroll(self):
        realtime = self.document['realtime_chat']
        for key in ('chat_auto_scroll', 'summary_auto_scroll', 'actions_template_name', 'summary_template_name'):
            realtime.pop(key)
        self.document['web']['realtime_auto_scroll'] = False
        self.write()
        config = self.service.realtime_chat.state(self.cid)['config']
        self.assertFalse(config['chat_auto_scroll'])
        self.assertFalse(config['summary_auto_scroll'])
        self.assertEqual(defaults.get('realtime_chat', 'actions_template_name'), '')
        realtime['auto_scroll'] = True
        realtime['chat_auto_scroll'] = False
        self.write()
        config = self.service.realtime_chat.state(self.cid)['config']
        self.assertFalse(config['chat_auto_scroll'])
        self.assertTrue(config['summary_auto_scroll'])

    def test_popup_first_write_keeps_other_release_defaults_and_saved_values(self):
        self.document['realtime_popup'].update(font_size=9, opacity=70)
        self.write()
        popup = self.service.realtime_popups
        self.assertEqual((popup.font_size(), popup.opacity()), (9,70))
        popup.native = Mock()
        popup.native.valid.return_value = True
        popup.windows[self.cid] = {'hwnd':123, 'owner':456}
        popup.set_opacity(self.cid, 80)
        self.assertEqual(popup.font_size(), 9)
        popup.set_font_size(self.cid, 4)
        self.assertEqual(popup.opacity(), 80)
        self.document['realtime_popup'].update(font_size=20, opacity=100)
        self.write()
        self.assertEqual((popup.font_size(), popup.opacity()), (4,80))

    def test_graph_defaults_apply_without_overwriting_saved_layout(self):
        self.document['research_graph'].update(snap=False, wheel_zoom=False, mode='hand')
        self.write()
        mid = self.service.store.add_message(self.cid, 'bot', 'ChatGPT', 'Root')
        base = f'/api/conversations/{self.cid}/research'
        node = self.post(base + '/import', {'message_id':mid}).json()
        store = self.service.research.store
        layout = store.graph_layout(self.cid, node['id'])
        self.assertFalse(layout['snap'])
        self.assertEqual(layout['mode'], 'hand')
        store.save_graph_layout(self.cid, node['id'], {'snap':True})
        self.assertTrue(store.graph_layout(self.cid, node['id'])['snap'])
        self.assertFalse(store.graph_layout(self.cid, node['id'])['wheel_zoom'])

    def test_invalid_release_values_fail_with_field_name(self):
        for section, key, value in [('settings','chat_screenshot','false'), ('realtime_popup','font_size',0),
                                    ('realtime_chat','interval',2),
                                    ('realtime_chat','upload_timeout_seconds',0),
                                    ('realtime_chat','upload_timeout_seconds',1801),
                                    ('research','tab_mode','both'), ('web','research_view','both'),
                                    ('settings','ollama_base_url','file:///C:/example'),
                                    ('settings','cloudflare_account_id','bad-id'),
                                    ('settings','transcript_export_max_lines',-1),
                                    ('settings','llm_tab_overrides',{'chat': {'provider': 'ollama', 'model': 'invalid name'}}),
                                    ('settings','llm_tab_overrides',{'translation': None}),
                                    ('web','theme','blue')]:
            with self.subTest(section=section, key=key):
                data = json.loads(json.dumps(self.document))
                data[section][key] = value
                with self.assertRaisesRegex(ValueError, section + r'\.' + key):
                    defaults.validate(data)
        data['extra'] = {}
        with self.assertRaises(ValueError):
            defaults.validate(data)
        path = self.bundle / 'config/defaults.json'
        path.write_text('{"schema_version":1,"schema_version":2}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'duplicate key'):
            defaults.check()
        self.write()

    def test_only_bundle_config_is_loaded_and_both_builders_include_it(self):
        # A user-data copy is not the release configuration.
        self.document['settings']['chat_max_lines'] = 19
        self.write()
        with patch.object(paths, 'DATA_DIR', self.root / 'user-data'):
            self.assertEqual(settings.Settings().chat_max_lines, 19)
        root = Path(__file__).resolve().parents[1]
        for filename in ('build_web_exe.py', 'build_exe.py'):
            spec = importlib.util.spec_from_file_location('builder', root / 'packaging' / filename)
            builder = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(builder)
            args = builder.pyinstaller_args('v1.2.3', self.root/'version.txt') if 'web' in filename else builder.pyinstaller_args(False)
            self.assertIn(str(root/'config/defaults.json') + ';config', args)
            self.assertFalse(any('settings.json' in arg for arg in args))


if __name__ == '__main__':
    unittest.main()
