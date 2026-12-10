import json
import threading
import time
import unittest
from unittest.mock import patch

import test_web_api as fixtures
from caption.chatgpt import ChromeChatGPTTab, ChatGPTCancelled, ChatGPTCopyError, ChatGPTTabLimitReached, ChatGPTVerificationRequired
from caption.settings import Settings
from caption.shared_access import BusyError
from web_api import llm
from web_api.realtime_chat import parse_actions
from web_api.realtime_chat_store import transcript_delta, RealtimeChatStore
from web_api.conversation_archive import export_conversation, import_conversation


def tab(key):
    return ChromeChatGPTTab(key=key, title=key, label=key, url='https://chatgpt.com/', focused=False)


def copied_json(value):
    """ChatGPT Copy response's Markdown representation of plain displayed JSON."""
    lines = json.dumps(value, ensure_ascii=False, indent=2).splitlines()
    return '\\\n'.join('&#x20;' + line if line.startswith(' ') else line for line in lines)


class DeltaTests(unittest.TestCase):
    def test_delta_caps_backlog_without_repeating_or_dropping_text(self):
        lines = [dict(origin=str(i), source_text=text) for i, text in enumerate(['Old context', 'abcdefghi', 'Later'])]
        first, cursor = transcript_delta(lines, {}, initial_limit=2, max_chars=5)
        second, cursor = transcript_delta(lines, cursor, max_chars=7)
        third, cursor = transcript_delta(lines, cursor, max_chars=7)
        self.assertEqual((first, second, third), ('abcde', 'fghi\nLa', 'ter'))
        self.assertEqual(transcript_delta(lines, cursor)[0], '')
        lines.append(dict(origin='3', source_text='Brand new'))
        self.assertEqual(transcript_delta(lines, cursor)[0], 'Brand new')
        with self.assertRaisesRegex(ValueError, 'mốc transcript'):
            transcript_delta(lines, {'origin': 'missing'})

    def test_json_is_validated_not_treated_as_code(self):
        actions = parse_actions('```json\n{"actions":[{"label":"NVIDIA?","prompt":"Explain NVIDIA"}]}\n```')
        self.assertEqual(actions[0]['prompt'], 'Explain NVIDIA')
        self.assertTrue(actions[0]['id'])
        for value in ('not JSON', '[]', '{"actions":[{"label":4,"prompt":"a"}]}', '{"actions":[null]}'):
            with self.assertRaises(ValueError):
                parse_actions(value)

    def test_markdown_copy_indentation_and_hard_breaks_preserve_prompt_content(self):
        prompt = 'Explain "A & B": literal &#x20; &nbsp; &quot; &#10;, path C:\\temp\\new, math \\alpha.\nSecond line.'
        value = {'actions':[{'label':'Giải thích "khái niệm"', 'prompt':prompt}]}
        for text in (json.dumps(value), copied_json(value), copied_json(value).replace('\n','\r\n'),
                     '\ufeff```json\n'+copied_json(value)+'\n```',
                     copied_json(value).replace('&#x20;', '&nbsp;', 1)):
            self.assertEqual(parse_actions(text)[0]['prompt'], prompt)
            self.assertEqual(parse_actions(text)[0]['label'], value['actions'][0]['label'])

    def test_copy_cleanup_does_not_guess_invalid_json_or_schema(self):
        for text in ('{"actions":[{"label":"x","prompt":"unterminated}]}',
                     '{"actions": [broken]}', '{"actions":[] trailing}',
                     '{"actions": [{"label":"x", "prompt":"real\nnewline"}]}'):
            with self.assertRaisesRegex(ValueError, 'Không đọc được JSON'):
                parse_actions(text)
        with self.assertRaisesRegex(ValueError, 'trường actions'):
            parse_actions('{"result": []}')
        with self.assertRaisesRegex(ValueError, 'label và prompt'):
            parse_actions('{"actions":[{"label":"x"}]}')


class RealtimeChatTests(unittest.TestCase):
    post = fixtures.WebApiTests.post

    def setUp(self):
        fixtures.WebApiTests.setUp(self)
        self.rt = self.service.realtime_chat
        self.base = f'/api/conversations/{self.cid}/realtime-chat'
        self.config = {**self.rt.defaults(), 'selected_tab':'actions-tab', 'summary_tab':'summary-tab',
                       'interval':5, 'screenshot':False, 'attach_transcript':True, 'max_lines':0}
        self.rt.store.save(self.cid, self.config)
        self.calls = []
        self.powers = []
        self.calls_lock = threading.Lock()
        self.chrome_patches = [
            patch('web_api.realtime_chat.chatgpt.list_chrome_chatgpt_tabs', return_value=[tab('actions-tab'), tab('summary-tab')]),
            patch('web_api.realtime_chat.chatgpt.ask', side_effect=self.ask),
        ]
        for item in self.chrome_patches:
            item.start()
        self.add_line('First new transcript')

    def tearDown(self):
        self.rt.close()
        for item in reversed(self.chrome_patches):
            item.stop()
        fixtures.WebApiTests.tearDown(self)

    def add_line(self, text):
        path = self.service.conversation(self.cid).folder / 'transcript.txt'
        with path.open('a', encoding='utf-8') as output:
            output.write('[00:01] ' + text + '\n')

    def ask(self, prompt, files, on_status, **kwargs):
        from caption import defaults
        self.assertEqual(kwargs['upload_timeout_s'], defaults.get('realtime_chat', 'upload_timeout_seconds'))
        with self.calls_lock:
            self.calls.append((kwargs['selected_tab'], prompt, files, kwargs['new_chat']))
            self.powers.append((kwargs['selected_tab'], kwargs['power']))
        on_status('Fake response')
        kwargs['on_sent']()
        kwargs['on_response_source']({'response_conversation_url':'https://chatgpt.com/c/test', 'response_position':2})
        kwargs['on_response_tab']('Realtime ChatGPT')
        if kwargs['selected_tab'] == 'summary-tab':
            return 'Summary of new content'
        if '"actions"' in prompt:
            return '{"actions":[{"label":"Explain","prompt":"Explain the concept"}]}'
        return 'Answer to the question'

    def wait_for(self, condition):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(.02)
        self.fail('Realtime worker did not reach expected state: ' + str(self.rt.state(self.cid)['lanes']))

    def start(self):
        result = self.post(self.base + '/start', self.config)
        self.assertEqual(result.status_code, 200, result.text)

    def done(self, kind):
        return [e for e in self.rt.store.history(self.cid) if e['kind'] == kind and e['status'] == 'done']

    def failed(self, kind):
        lane = 'summary' if kind == 'summary' else 'actions'
        return next((f for f in self.rt.state(self.cid)['lanes'][lane]['failures'] if f['kind'] == kind), None)

    def retry(self, kind):
        failure = self.failed(kind)
        self.assertIsNotNone(failure)
        return self.post(self.base + '/retry/' + kind, {'failure_id': failure['id']})

    def due(self):
        with self.rt.lock:
            for lane in self.rt.busy:
                self.rt.runtime[self.cid, lane]['due'] = 0

    def test_two_lanes_run_concurrently_and_delta_is_sent_only_once(self):
        gate = threading.Barrier(2)
        normal = self.ask
        def parallel(*args, **kwargs):
            gate.wait(timeout=3)
            return normal(*args, **kwargs)
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=parallel):
            self.start()
            self.wait_for(lambda: self.done('actions') and self.done('summary'))
            self.assertEqual(len(self.calls), 2)
            self.add_line('Second delta only')
            self.due()
            self.wait_for(lambda: len(self.done('actions')) == 2 and len(self.done('summary')) == 2)
        for _, prompt, _, _ in self.calls[2:]:
            self.assertIn('Second delta only', prompt)
            self.assertNotIn('First new transcript', prompt)
        self.due()
        time.sleep(.4)
        self.assertEqual(len(self.calls), 4)
        state = self.client.get(self.base).json()
        self.assertEqual(state['actions'][0]['label'], 'Explain')
        self.assertEqual(self.done('summary')[0]['response_source']['response_position'], 2)

    def test_summary_retry_uses_original_batch_while_chat_keeps_running(self):
        failed_once = False
        returned = threading.Event()
        release = threading.Event()

        def ask(prompt, files, on_status, **kwargs):
            nonlocal failed_once
            if kwargs['selected_tab'] == 'summary-tab':
                if not failed_once:
                    failed_once = True
                    kwargs['on_sent']()
                    raise RuntimeError('Summary failed after sending')
                if 'First new transcript' in prompt:
                    returned.set()
                    self.assertTrue(release.wait(5))
            return self.ask(prompt, files, on_status, **kwargs)

        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=ask):
            try:
                self.start()
                self.wait_for(lambda: self.failed('summary') and self.done('actions'))
                original = next(e for e in self.rt.store.history(self.cid) if e['kind'] == 'summary')
                self.add_line('Second transcript while summary is paused')
                self.due()
                self.wait_for(lambda: len(self.done('actions')) == 2)
                self.assertFalse(self.done('summary'))
                self.assertEqual(self.retry('summary').status_code, 202)
                self.assertTrue(returned.wait(4))
                self.assertEqual(self.retry('summary').status_code, 409)
                request = self.post(self.base + '/messages', {'message': 'Can chat still reply?'})
                self.assertEqual(request.status_code, 200, request.text)
                self.wait_for(lambda: self.done('chat'))
            finally:
                release.set()
            self.wait_for(lambda: self.done('summary') and not self.failed('summary') and not self.rt.busy['summary'])
            self.assertEqual(self.done('summary')[0]['id'], original['id'])
            self.due()
            self.wait_for(lambda: len(self.done('summary')) == 2)
        prompts = [prompt for tab, prompt, _, _ in self.calls if tab == 'summary-tab']
        self.assertIn('First new transcript', prompts[0])
        self.assertNotIn('Second transcript', prompts[0])
        self.assertNotIn('First new transcript', prompts[1])
        self.assertIn('Second transcript', prompts[1])

    def test_manual_retry_reuses_failed_question_once_with_realtime_stopped(self):
        failed_once = False

        def ask(prompt, files, on_status, **kwargs):
            nonlocal failed_once
            if 'Original question' in prompt and not failed_once:
                failed_once = True
                raise RuntimeError('Question failed')
            return self.ask(prompt, files, on_status, **kwargs)

        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=ask):
            self.start()
            self.wait_for(lambda: self.done('actions') and self.done('summary'))
            eid = self.post(self.base + '/messages', {'message': 'Original question'}).json()['id']
            self.wait_for(lambda: self.failed('chat'))
            self.post(self.base + '/stop')
            self.add_line('New lines after stop')
            self.assertEqual(self.retry('chat').status_code, 202)
            self.wait_for(lambda: self.done('chat') and not self.rt.busy['actions'])
            self.assertEqual(self.done('chat')[0]['id'], eid)
            self.assertFalse(self.rt.state(self.cid)['running'])
            self.due()
            time.sleep(.45)
        self.assertEqual(len(self.calls), 3)
        self.assertIn('Original question', self.calls[-1][1])
        self.assertNotIn('New lines after stop', self.calls[-1][1])

    def test_retrying_suggestions_does_not_rewind_a_newer_chat_cursor(self):
        failed_once = False

        def ask(prompt, files, on_status, **kwargs):
            nonlocal failed_once
            if '"actions"' in prompt and not failed_once:
                failed_once = True
                return 'Invalid suggestions JSON'
            return self.ask(prompt, files, on_status, **kwargs)

        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=ask):
            self.start()
            self.wait_for(lambda: self.failed('actions') and self.done('summary'))
            self.add_line('Already consumed by the next question')
            self.post(self.base + '/messages', {'message': 'Read the latest line'})
            self.wait_for(lambda: self.done('chat'))
            self.assertTrue(self.failed('actions'))
            cursor = self.rt.store.settings(self.cid, {})[1]['actions']
            self.assertEqual(self.retry('actions').status_code, 202)
            self.wait_for(lambda: self.done('actions') and not self.failed('actions') and not self.rt.busy['actions'])
            self.assertEqual(self.rt.store.settings(self.cid, {})[1]['actions'], cursor)
        self.assertIn('First new transcript', self.calls[-1][1])
        self.assertNotIn('Already consumed by the next question', self.calls[-1][1])

    def test_switching_model_keeps_only_fifty_previous_characters_for_both_lanes(self):
        tail = '0123456789' * 5
        self.add_line('Previously sent material ' + tail)
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        self.assertTrue(all('First new transcript' in prompt for _, prompt, _, _ in self.calls))
        self.post(self.base + '/stop')
        self.wait_for(lambda: not any(self.rt.busy.values()))

        settings = Settings.load()
        settings.ollama_base_url = 'http://127.0.0.1:11434'
        settings.save()
        override = f'/api/conversations/{self.cid}/llm-tabs/realtime'

        def select(provider, model):
            result = self.client.put(override, json={'provider': provider, 'model': model}, headers=self.headers)
            self.assertEqual(result.status_code, 200, result.text)

        def stop():
            self.assertTrue(self.post(self.base + '/stop').is_success)
            self.wait_for(lambda: not any(self.rt.busy.values()))

        calls = []
        normal_ask = llm.ask

        def ask(settings, target, prompt, files, on_status, **options):
            if target['provider'] == 'chatgpt':
                return normal_ask(settings, target, prompt, files, on_status, **options)
            calls.append((target['model'], prompt, options['history']))
            return '{"actions":[]}' if 'KẾT THÚC DỮ LIỆU' in prompt else 'Ollama answer'

        with patch('web_api.realtime_chat.llm.ask', side_effect=ask):
            select('ollama', 'test:first')
            self.start()
            self.wait_for(lambda: all(lane.get('detail') == 'Chưa có transcript mới'
                for lane in self.rt.state(self.cid)['lanes'].values()))
            self.assertFalse(calls)

            self.assertTrue(self.post(self.base + '/messages', {'message': 'What did they just say?'}).is_success)
            self.wait_for(lambda: len(self.done('chat')) == 1)
            self.assertIn(f'<ngu_canh_truoc>\n{tail}\n</ngu_canh_truoc>', calls[0][1])
            self.assertNotIn('<transcript_moi>', calls[0][1])

            self.add_line('New after switching to Ollama')
            self.due()
            self.wait_for(lambda: len(self.done('actions')) == len(self.done('summary')) == 2)
            for _, prompt, _ in calls[1:]:
                if 'KẾT THÚC DỮ LIỆU' in prompt:
                    self.assertNotIn('<ngu_canh_truoc>', prompt)
                else:
                    self.assertIn(f'<ngu_canh_truoc>\n{tail}\n</ngu_canh_truoc>', prompt)
                self.assertIn('<transcript_moi>\nNew after switching to Ollama\n</transcript_moi>', prompt)
                self.assertNotIn('Previously sent material', prompt)
            stop()

            self.add_line('More from the existing Ollama session')
            self.start()
            self.wait_for(lambda: len(self.done('actions')) == len(self.done('summary')) == 3)
            for _, prompt, _ in calls[3:]:
                self.assertIn('<ngu_canh_truoc>\nNew after switching to Ollama\n</ngu_canh_truoc>', prompt)
                self.assertIn('<transcript_moi>\nMore from the existing Ollama session\n</transcript_moi>', prompt)
                self.assertNotIn('Previously sent material', prompt)
            stop()

            old_revision = self.rt.store.target_session(self.cid)['revision']
            old_event = self.done('actions')[-1]
            select('ollama', 'test:second')
            self.rt.store.update(old_event['id'], 'done', old_event['answer'], source=old_event['response_source'],
                cursor={'origin': 'stale-cursor', 'offset': 1}, lane='actions', provider='ollama', revision=old_revision)
            self.assertTrue(self.post(self.base + '/messages', {'message': 'What is the context now?'}).is_success)
            self.wait_for(lambda: len(self.done('chat')) == 2)
            model, prompt, history = calls[-1]
            self.assertEqual(model, 'test:second')
            self.assertFalse(history)
            self.assertNotIn('<transcript_moi>', prompt)
            self.assertIn('<ngu_canh_truoc>\n', prompt)
            self.assertEqual(len(prompt.split('<ngu_canh_truoc>\n')[1].split('\n</ngu_canh_truoc>')[0]), 50)

            select('chatgpt', '')
            self.add_line('New after returning to ChatGPT')
            self.start()
            self.wait_for(lambda: len(self.done('actions')) == len(self.done('summary')) == 4)
            for _, prompt, _, _ in self.calls[-2:]:
                self.assertNotIn('First new transcript', prompt)
                self.assertIn('<transcript_moi>\nNew after returning to ChatGPT\n</transcript_moi>', prompt)
                self.assertEqual(len(prompt.split('<ngu_canh_truoc>\n')[1].split('\n</ngu_canh_truoc>')[0]), 50)

    def test_global_model_switch_applies_to_saved_cursors_from_older_versions(self):
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        self.post(self.base + '/stop')
        self.wait_for(lambda: not any(self.rt.busy.values()))
        with self.service.store._connect() as db:
            db.execute('DELETE FROM realtime_chat_targets WHERE conversation_id=?', (self.cid,))

        result = self.client.patch('/api/settings', headers=self.headers,
            json={'llm_provider': 'ollama', 'ollama_base_url': 'http://127.0.0.1:11434', 'ollama_model': 'test:local'})
        self.assertEqual(result.status_code, 200, result.text)
        self.add_line('First transcript after saving the global setting')
        with patch('web_api.realtime_chat.llm.ask', side_effect=lambda s, t, p, *a, **kw:
            '{"actions":[]}' if 'KẾT THÚC DỮ LIỆU' in p else 'New summary') as ask:
            self.start()
            self.wait_for(lambda: len(self.done('actions')) == len(self.done('summary')) == 2)
        for call in ask.call_args_list:
            self.assertIn('<ngu_canh_truoc>\nFirst new transcript\n</ngu_canh_truoc>', call.args[2])
            self.assertIn('<transcript_moi>\nFirst transcript after saving the global setting\n</transcript_moi>', call.args[2])

    def test_exhausted_tab_pauses_only_its_lane_and_keeps_transcript_cursor(self):
        settings = Settings.load()
        settings.chatgpt_plan = 'free'
        settings.save()
        blocked = []

        def ask(*args, **kwargs):
            if kwargs['selected_tab'] == 'actions-tab':
                blocked.append(True)
                raise ChatGPTTabLimitReached()
            return self.ask(*args, **kwargs)

        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=ask):
            self.start()
            self.wait_for(lambda: self.rt.state(self.cid)['lanes']['actions'].get('status') == 'error')
            self.wait_for(lambda: self.done('summary'))
            state = self.rt.state(self.cid)
            self.assertTrue(state['free_plan'])
            self.assertEqual(state['lanes']['actions']['error_code'], 'chatgpt_tab_limit_reached')
            self.assertEqual(self.rt.store.settings(self.cid, {})[1]['actions'], {})
            self.add_line('New transcript after quota reached')
            self.due()
            self.wait_for(lambda: len(self.done('summary')) == 2)
        self.assertEqual(blocked, [True])

    def test_response_position_survives_a_realtime_copy_failure(self):
        source = {'response_conversation_url':'https://chatgpt.com/c/test', 'response_position':4}

        def ask(*args, **kwargs):
            if kwargs['selected_tab'] == 'actions-tab':
                kwargs['on_sent']()
                kwargs['on_response_source'](source)
                event = self.rt.store.history(self.cid)
                self.assertEqual(next(row for row in event if row['kind'] == 'actions')['response_source'], source)
                raise ChatGPTCopyError('Copy failed', source)
            return self.ask(*args, **kwargs)

        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=ask):
            self.start()
            self.wait_for(lambda: self.rt.state(self.cid)['lanes']['actions'].get('status') == 'error')
        event = next(row for row in self.rt.store.history(self.cid) if row['kind'] == 'actions')
        self.assertEqual(event['detail'], 'Copy failed')
        self.assertEqual(event['response_source']['response_position'], 4)

    def test_prompt_templates_persist_and_each_lane_uses_saved_snapshot(self):
        url = '/api/realtime-prompts'
        defaults = self.client.get(url).json()
        self.assertIn('"actions"', defaults['actions'][0]['text'])
        for kind, text in [('actions', 'CUSTOM ACTIONS: return "actions" JSON'), ('summary', 'CUSTOM SUMMARY: decisions only')]:
            value = dict(name='Meeting', text=text)
            self.assertEqual(self.post(url + '/' + kind, value).status_code, 200)
            self.assertEqual(self.post(url + '/' + kind, value).status_code, 400)
            self.config[kind + '_template'] = value['name']
            self.config[kind + '_prompt'] = value['text']
        self.rt.save(self.cid, self.config)
        # Editing a reusable template must not mutate an existing conversation.
        self.assertEqual(self.post(url + '/actions', dict(name='Meeting', text='EDITED TEMPLATE', overwrite=True)).status_code, 200)
        self.assertEqual(self.client.get(url).json()['actions'][1]['text'], 'EDITED TEMPLATE')
        stored, _ = RealtimeChatStore(self.service.store).settings(self.cid, {})
        self.assertEqual(stored['actions_prompt'], self.config['actions_prompt'])
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        for key, prompt, _, _ in self.calls:
            kind = 'summary' if key == 'summary-tab' else 'actions'
            self.assertTrue(prompt.startswith(self.config[kind + '_prompt']))
            self.assertIn('<transcript_moi>\nFirst new transcript', prompt)
        # Start/Stop settings lock also covers prompt text and template selection.
        with self.assertRaises(BusyError):
            self.rt.save(self.cid, {**self.config, 'summary_prompt':'changed'})

    def test_prompt_template_validation_and_legacy_defaults(self):
        for body in (dict(name=' ', text='x'), dict(name='x', text=' '), dict(name='missing', text='x', overwrite=True)):
            self.assertEqual(self.post('/api/realtime-prompts/actions', body).status_code, 400)
        self.assertEqual(self.post('/api/realtime-prompts/invalid', dict(name='x', text='x')).status_code, 422)
        old = {key: value for key, value in self.config.items() if key not in ('actions_prompt','summary_prompt','actions_template','summary_template')}
        old['summary_prompt'] = None
        self.rt.store.save(self.cid, old)
        self.assertTrue(self.rt.state(self.cid)['config']['summary_prompt'])
        with self.assertRaises(ValueError):
            self.rt.save(self.cid, {'summary_prompt':'  '})

    def test_action_and_manual_questions_use_same_tab_and_prompt_and_keep_context(self):
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        aid = self.rt.state(self.cid)['actions'][0]['id']
        self.assertEqual(self.post(self.base + '/messages', {'action_id': aid}).status_code, 200)
        self.wait_for(lambda: self.done('chat'))
        self.assertIn('Explain the concept', self.calls[-1][1])
        self.assertEqual(self.calls[-1][0], 'actions-tab')
        self.assertFalse(self.calls[-1][3])
        self.post(self.base + '/messages', {'message': 'My own question'})
        self.wait_for(lambda: len(self.done('chat')) == 2)
        self.assertIn('My own question', self.calls[-1][1])
        self.assertNotIn('First new transcript', self.calls[-1][1])
        self.assertEqual(self.post(self.base + '/messages', {'action_id':'stale-id'}).status_code, 400)

    def test_copied_markdown_json_creates_buttons_without_pausing_or_resending(self):
        normal = self.ask
        def markdown_reply(*args, **kwargs):
            answer = normal(*args, **kwargs)
            if kwargs['selected_tab']=='actions-tab':
                return copied_json(json.loads(answer))
            return answer
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=markdown_reply):
            self.start()
            self.wait_for(lambda: self.done('actions') and self.done('summary'))
            state = self.rt.state(self.cid)
            self.assertEqual(state['actions'][0]['label'], 'Explain')
            self.assertNotEqual(state['lanes']['actions']['status'], 'error')
            self.due()
            time.sleep(.4)
            self.assertEqual(len(self.calls), 2)

    def test_saved_format_errors_are_repaired_locally_without_changing_cursors(self):
        raw = copied_json({'actions':[{'label':'Recovered', 'prompt':'Explain the saved concept'}]})
        eid = self.rt.store.create(self.cid, 'actions')
        source = {'response_conversation_url':'https://chatgpt.com/c/saved','response_position':3}
        self.rt.store.update(eid, 'error', raw, source=source, cursor={'origin':'sent-origin','offset':42}, lane='actions')
        invalid = self.rt.store.create(self.cid, 'actions')
        self.rt.store.update(invalid, 'error', 'Not JSON')
        chat = self.rt.store.create(self.cid, 'chat')
        self.rt.store.update(chat, 'error', raw)
        before = self.rt.store.settings(self.cid, {})
        self.assertEqual(self.rt.store.repair_actions(parse_actions), 1)
        self.assertEqual(self.rt.store.repair_actions(parse_actions), 0)
        self.assertEqual(self.rt.store.settings(self.cid, {}), before)
        events = {row['id']:row for row in self.rt.store.history(self.cid)}
        self.assertEqual(events[eid]['status'], 'done')
        self.assertEqual(events[eid]['response_source'], source)
        self.assertEqual(events[invalid]['status'], 'error')
        self.assertEqual(events[chat]['answer'], raw)
        self.assertEqual(self.rt.state(self.cid)['actions'][0]['label'], 'Recovered')
        self.assertEqual(self.calls, [])

    def test_user_request_preempts_suggestions_while_summary_keeps_running(self):
        automatic = {key: threading.Event() for key in ('actions-tab', 'summary-tab')}
        suggestions_cancelled, finish_summary = threading.Event(), threading.Event()
        manual_entered, finish_manual = threading.Event(), threading.Event()
        def slow(prompt, *args, **kwargs):
            key = kwargs['selected_tab']
            if 'Priority question' in prompt:
                manual_entered.set()
                self.assertTrue(finish_manual.wait(8))
            if not automatic[key].is_set():
                kwargs['on_sent']()
                automatic[key].set()
                if key == 'actions-tab':
                    self.assertTrue(kwargs['cancel_event'].wait(4))
                    suggestions_cancelled.set()
                    raise ChatGPTCancelled('Preempted')
                self.assertTrue(finish_summary.wait(4))
                self.assertFalse(kwargs['cancel_event'].is_set())
            return self.ask(prompt, *args, **kwargs)

        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=slow):
            self.start()
            self.assertTrue(all(event.wait(3) for event in automatic.values()))
            before = self.rt.store.settings(self.cid, {})[1]
            self.assertEqual(self.post(self.base + '/messages', {'message':'Priority question'}).status_code, 200)
            self.assertTrue(manual_entered.wait(2))
            self.assertTrue(suggestions_cancelled.is_set())
            self.assertEqual(self.rt.store.settings(self.cid, {})[1], before)
            finish_summary.set()
            self.wait_for(lambda: self.done('summary'))
            self.add_line('Added during priority reply')
            self.due()
            self.wait_for(lambda: len(self.done('summary')) == 2)
            self.assertFalse(self.done('chat'))
            self.assertFalse(self.done('actions'))
            self.assertIn('Added during priority reply', self.calls[-1][1])
            self.assertNotIn('First new transcript', self.calls[-1][1])
            with self.rt.lock:
                summary_runtime = self.rt.runtime[self.cid, 'summary']
                summary_runtime['due'] = time.monotonic() + 60
                summary_due = summary_runtime['due']
            finish_manual.set()
            self.wait_for(lambda: self.done('chat') and not any(self.rt.busy.values()))
            self.assertEqual(summary_runtime['due'], summary_due)
            self.assertNotIn('First new transcript', self.calls[-1][1])
            self.due()
            self.wait_for(lambda: self.done('actions'))
        self.assertIn('Added during priority reply', self.calls[-1][1])
        self.assertNotIn('First new transcript', self.calls[-1][1])
        cancelled_events = [e for e in self.rt.store.history(self.cid) if e['status'] == 'cancelled']
        self.assertEqual([e['kind'] for e in cancelled_events], ['actions'])

    def test_latest_action_replaces_active_and_queued_questions(self):
        # An already prepared tab accepts user questions even with auto mode stopped.
        entered, release = threading.Event(), threading.Event()
        eid = self.rt.store.create(self.cid, 'actions')
        self.rt.store.update(eid, 'done', json.dumps(parse_actions('{"actions":[{"label":"Latest","prompt":"Latest action"}]}')))
        aid = self.rt.state(self.cid)['actions'][0]['id']
        normal = self.ask
        def slow(prompt, *args, **kwargs):
            if 'Old active question' in prompt:
                entered.set()
                self.assertTrue(kwargs['cancel_event'].wait(4))
                self.assertTrue(release.wait(4))
                raise ChatGPTCancelled('Superseded')
            return normal(prompt, *args, **kwargs)
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=slow):
            self.post(self.base + '/messages', {'message':'Old active question'})
            self.assertTrue(entered.wait(3))
            self.post(self.base + '/messages', {'message':'Old queued question'})
            self.post(self.base + '/messages', {'action_id':aid})
            release.set()
            self.wait_for(lambda: self.done('chat'))
        self.assertEqual(len(self.calls), 1)
        self.assertIn('Latest action', self.calls[0][1])
        events = [e for e in self.rt.store.history(self.cid) if e['kind'] == 'chat']
        self.assertEqual([e['status'] for e in events], ['cancelled','cancelled','done'])
        self.assertFalse(self.rt.state(self.cid)['running'])

    def test_stop_cancels_priority_request_before_previous_worker_releases(self):
        entered, release = threading.Event(), threading.Event()
        def slow(*args, **kwargs):
            entered.set()
            self.assertTrue(kwargs['cancel_event'].wait(4))
            self.assertTrue(release.wait(4))
            raise ChatGPTCancelled('Stopped')
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=slow):
            self.post(self.base + '/messages', {'message':'Old active question'})
            self.assertTrue(entered.wait(3))
            self.post(self.base + '/messages', {'message':'New priority question'})
            self.post(self.base + '/stop')
            release.set()
            self.wait_for(lambda: not any(self.rt.busy.values()))
        self.assertEqual([e['status'] for e in self.rt.store.history(self.cid)], ['cancelled','cancelled'])
        self.assertEqual(self.calls, [])

    def test_capture_pause_stops_both_realtime_lanes_for_either_source(self):
        for source in ('windows', 'chatgpt'):
            with self.subTest(source=source):
                settings = fixtures.settings.Settings.load()
                settings.web_capture_source = source
                settings.save()
                entered = {key: threading.Event() for key in ('actions-tab', 'summary-tab')}

                def slow(*args, **kwargs):
                    entered[kwargs['selected_tab']].set()
                    self.assertTrue(kwargs['cancel_event'].wait(4))
                    raise ChatGPTCancelled('Stopped')

                with patch('web_api.service.chatgpt_dictation.ChatGPTDictationReader',
                           side_effect=lambda emit, return_tab: fixtures.FakeReader(emit)), \
                     patch('web_api.realtime_chat.chatgpt.ask', side_effect=slow):
                    self.assertEqual(self.post(f'/api/conversations/{self.cid}/capture').status_code, 200)
                    self.start()
                    self.assertTrue(all(event.wait(3) for event in entered.values()))
                    response = self.post('/api/capture/pause')
                    self.assertEqual(response.status_code, 200)
                    self.assertFalse(response.json()['capture']['active'])
                    self.assertFalse(self.rt.state(self.cid)['running'])
                    self.wait_for(lambda: not any(self.rt.busy.values()))
                    self.assertTrue(all(e['status'] == 'cancelled' for e in self.rt.store.history(self.cid)))
                    # Resuming capture alone must not restart realtime chat.
                    self.post(f'/api/conversations/{self.cid}/capture')
                    self.assertFalse(self.rt.state(self.cid)['running'])
                    self.post('/api/capture/pause')

    def test_capture_pause_during_tab_preparation_prevents_late_start(self):
        entered, release = threading.Event(), threading.Event()
        result = []

        def slow_tabs():
            entered.set()
            self.assertTrue(release.wait(4))
            return [tab('actions-tab'), tab('summary-tab')]

        with patch('web_api.realtime_chat.chatgpt.list_chrome_chatgpt_tabs', side_effect=slow_tabs):
            thread = threading.Thread(target=lambda: result.append(self.post(self.base + '/start', self.config)))
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.post('/api/capture/pause').status_code, 200)
            finally:
                release.set()
                thread.join(timeout=4)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result[0].status_code, 200)
        state = self.rt.state(self.cid)
        self.assertFalse(state['running'])
        self.assertFalse(state['settings_locked'])
        self.assertEqual(self.calls, [])

    def test_bad_json_pauses_lane_without_resending_received_delta(self):
        normal = self.ask
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=lambda *a, **kw: 'bad JSON' if kw['selected_tab']=='actions-tab' else normal(*a, **kw)):
            self.start()
            self.wait_for(lambda: self.rt.state(self.cid)['lanes']['actions'].get('status') == 'error')
            _, cursors = self.rt.store.settings(self.cid, self.config)
            self.assertTrue(cursors['actions'])
            self.post(self.base + '/stop')
            self.wait_for(lambda: not any(self.rt.busy.values()))
        self.calls.clear()
        self.start()
        time.sleep(.4)
        self.assertFalse([c for c in self.calls if c[0] == 'actions-tab'])

    def test_verification_pauses_lane_and_exposes_notice_without_rotating_tabs(self):
        normal = self.ask
        blocked = []
        def ask(*args, **kwargs):
            if kwargs['selected_tab'] == 'actions-tab':
                blocked.append(kwargs['selected_tab'])
                raise ChatGPTVerificationRequired()
            return normal(*args, **kwargs)
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=ask), \
                patch('web_api.realtime_chat.chatgpt.open_new_chatgpt_tab') as opened:
            self.start()
            self.wait_for(lambda: self.rt.state(self.cid)['lanes']['actions'].get('status') == 'error')
            self.wait_for(lambda: self.done('summary'))
            lane = self.rt.state(self.cid)['lanes']['actions']
            self.assertEqual(lane['error_code'], 'chatgpt_verification_required')
            _, cursors = self.rt.store.settings(self.cid, self.config)
            self.assertFalse(cursors['actions'])
            self.add_line('More transcript while waiting for verification')
            self.due()
            time.sleep(.5)
            self.assertEqual(blocked, ['actions-tab'])
            opened.assert_not_called()

    def test_new_tabs_are_created_once_and_settings_and_cursor_survive_restart(self):
        self.config.update(selected_tab='', summary_tab='')
        self.rt.store.save(self.cid, self.config)
        with patch('web_api.realtime_chat.chatgpt.open_new_chatgpt_tab', side_effect=[tab('actions-tab'), tab('summary-tab')]) as opener:
            self.start()
            self.wait_for(lambda: self.done('actions') and self.done('summary'))
            self.assertEqual(opener.call_count, 2)
            self.post(self.base + '/stop')
            self.wait_for(lambda: not any(self.rt.busy.values()))
        saved, cursors = RealtimeChatStore(self.service.store).settings(self.cid, {})
        self.assertEqual(saved['selected_tab'], 'actions-tab')
        self.assertTrue(cursors['summary'])
        self.config = saved
        self.calls.clear()
        self.start()
        time.sleep(.4)
        self.assertEqual(self.calls, [])

    def test_settings_validation_and_replacement_of_missing_tabs(self):
        self.assertEqual(self.client.post(self.base+'/start', json=self.config).status_code, 403)
        self.assertEqual(self.post(self.base+'/start', {**self.config,'interval':0}).status_code, 422)
        self.rt.store.save(self.cid, {**self.config, 'selected_tab':'missing', 'summary_tab':'missing'})
        with patch('web_api.realtime_chat.chatgpt.open_new_chatgpt_tab', side_effect=[tab('actions-tab'), tab('summary-tab')]) as opener:
            self.start()
            self.assertEqual(opener.call_count, 2)
        result = self.client.put(self.base+'/settings', json=self.config, headers=self.headers)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.post(self.base+'/messages', {'message':'Bad path','files':['../../secrets']}).status_code, 400)

    def test_duplicate_stored_tab_is_replaced_for_summary_only(self):
        self.rt.store.save(self.cid, {**self.config, 'summary_tab':'actions-tab'})
        with patch('web_api.realtime_chat.chatgpt.open_new_chatgpt_tab', return_value=tab('summary-tab')) as opener:
            self.start()
            self.assertEqual(opener.call_count, 1)
        self.wait_for(lambda: self.done('actions') and self.done('summary'))

    def test_settings_are_locked_while_running_even_when_waiting_for_transcript(self):
        self.config.update(power=2, summary_power=2)
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        self.assertTrue(self.rt.state(self.cid)['settings_locked'])
        response = self.client.put(self.base+'/settings', headers=self.headers, json={**self.config, 'power':0, 'interval':60})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.rt.state(self.cid)['config']['power'], 2)
        self.assertEqual(self.rt.state(self.cid)['config']['interval'], 5)
        self.assertEqual(self.post(self.base+'/messages', {'message':'Question while settings are locked'}).status_code, 200)
        self.wait_for(lambda: self.done('chat'))
        self.post(self.base+'/stop')
        self.wait_for(lambda: not self.rt.state(self.cid)['settings_locked'])
        self.config['power'] = 0
        response = self.client.put(self.base+'/settings', headers=self.headers, json={**self.config,
            'new_chat':True, 'attach_transcript':False, 'attach_history':True, 'max_lines':1, 'selected_tab':'untrusted-tab'})
        self.assertEqual(response.status_code, 200)
        saved = response.json()
        self.assertEqual(saved['selected_tab'], 'actions-tab')
        self.assertTrue(saved['attach_transcript'])
        self.assertFalse(saved['new_chat'])
        self.assertFalse(saved['attach_history'])
        self.assertEqual(saved['max_lines'], 0)
        self.start()
        self.add_line('Added after changing Power')
        self.due()
        self.wait_for(lambda: len(self.done('actions'))==2 and len(self.done('summary'))==2)
        self.assertEqual(dict(self.powers[-2:]), {'actions-tab':0, 'summary-tab':2})
        for _, prompt, _, fresh in self.calls[-2:]:
            self.assertNotIn('First new transcript', prompt)
            self.assertIn('Added after changing Power', prompt)
            self.assertFalse(fresh)

    def test_new_conversations_inherit_last_explicit_settings_without_tab_state(self):
        def new_conversation(title):
            response = self.post('/api/conversations', {'title': title})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['id']

        untouched = new_conversation('Before saving')
        preferences = dict(interval=75, chat_auto_scroll=False, summary_auto_scroll=True, reply_power=2,
                           actions_template='Meeting', actions_prompt='Return suggestions for the meeting')
        response = self.client.put(self.base + '/settings', headers=self.headers, json=preferences)
        self.assertEqual(response.status_code, 200, response.text)
        next_cid = new_conversation('Inherits saved settings')
        saved, cursors = self.rt.store.settings(next_cid, {})
        for key, value in preferences.items():
            self.assertEqual(saved[key], value)
        self.assertNotIn('selected_tab', saved)
        self.assertNotIn('summary_tab', saved)
        self.assertEqual(cursors, {'actions': {}, 'summary': {}})
        state = self.rt.state(next_cid)
        self.assertFalse(state['config']['chat_auto_scroll'])
        self.assertTrue(state['config']['summary_auto_scroll'])
        self.assertFalse(state['running'])
        self.assertEqual(state['events'], [])
        self.assertEqual(state['config']['selected_tab'], '')
        self.assertEqual(self.rt.state(untouched)['config']['interval'], self.rt.defaults()['interval'])

        response = self.client.put(self.base + '/settings?remember=false', headers=self.headers, json={'interval': 120})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.rt.state(self.cid)['config']['interval'], 120)
        self.assertEqual(self.rt.state(new_conversation('After an implicit save'))['config']['interval'], 75)

        path = f'/api/conversations/{next_cid}/realtime-chat/settings'
        response = self.client.put(path, headers=self.headers, json={'interval': 95})
        self.assertEqual(response.status_code, 200, response.text)
        latest = self.rt.state(new_conversation('Inherits the later save'))['config']
        self.assertEqual(latest['interval'], 95)
        self.assertEqual(latest['actions_template'], 'Meeting')
        self.assertEqual(self.rt.state(self.cid)['config']['interval'], 120)

    def test_old_shared_scroll_setting_is_inherited_until_each_lane_is_saved(self):
        self.rt.store.save(self.cid, {'auto_scroll': False})
        config = self.rt.state(self.cid)['config']
        self.assertFalse(config['chat_auto_scroll'])
        self.assertFalse(config['summary_auto_scroll'])
        result = self.client.put(self.base + '/settings', headers=self.headers, json={'summary_auto_scroll': True})
        self.assertEqual(result.status_code, 200, result.text)
        config = self.rt.state(self.cid)['config']
        self.assertFalse(config['chat_auto_scroll'])
        self.assertTrue(config['summary_auto_scroll'])

    def test_independent_power_for_suggestions_manual_chat_and_summary(self):
        self.config.update(power=2, reply_power=1, summary_power=0)
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        self.assertEqual(dict(self.powers), {'actions-tab':2, 'summary-tab':0})
        aid = self.rt.state(self.cid)['actions'][0]['id']
        self.post(self.base+'/messages', {'action_id':aid})
        self.wait_for(lambda: self.done('chat'))
        self.assertEqual(self.powers[-1], ('actions-tab',1))
        self.post(self.base+'/messages', {'message':'Manual question'})
        self.wait_for(lambda: len(self.done('chat')) == 2)
        self.assertEqual(self.powers[-1], ('actions-tab',1))
        self.post(self.base+'/stop')
        self.wait_for(lambda: not self.rt.state(self.cid)['settings_locked'])
        saved, _ = RealtimeChatStore(self.service.store).settings(self.cid, {})
        self.assertEqual((saved['power'], saved['reply_power'], saved['summary_power']), (2, 1, 0))
        self.config.update(power=-1, reply_power=2, summary_power=1)
        self.assertEqual(self.client.put(self.base+'/settings', json=self.config, headers=self.headers).status_code,200)
        self.add_line('New content with independent effort')
        self.start()
        self.wait_for(lambda: len(self.done('actions'))==2 and len(self.done('summary'))==2)
        self.assertEqual(dict(self.powers[-2:]), {'actions-tab':None, 'summary-tab':1})
        self.post(self.base+'/messages', {'message':'After changing reply Power'})
        self.wait_for(lambda: len(self.done('chat')) == 3)
        self.assertEqual(self.powers[-1], ('actions-tab',2))

    def test_legacy_shared_power_is_inherited_and_summary_power_is_validated(self):
        self.config.update(power=2, summary_power=None)
        release_reply_power = self.config.pop('reply_power')
        self.rt.store.save(self.cid, self.config)
        state = self.client.get(self.base).json()
        self.assertEqual(state['config']['summary_power'], 2)
        self.assertEqual(state['config']['reply_power'], release_reply_power)
        for field in ('reply_power', 'summary_power'):
            for value in (-2, 3, True, 'High'):
                self.assertEqual(self.client.put(self.base+'/settings', headers=self.headers,
                    json={**self.config, field:value}).status_code,422)
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        self.assertEqual(dict(self.powers), {'actions-tab':2,'summary-tab':2})
        self.assertEqual(self.rt.store.settings(self.cid,{})[0]['summary_power'], 2)
        self.assertEqual(self.client.put(self.base+'/settings', headers=self.headers,
            json={**self.config,'summary_power':0}).status_code,409)

    def test_stop_after_delivery_then_restart_does_not_resend_without_new_transcript(self):
        release = threading.Event()
        def delivered_then_waiting(*args, **kwargs):
            self.ask(*args, **kwargs)  # Includes the send acknowledgement.
            self.assertTrue(kwargs['cancel_event'].wait(4))
            self.assertTrue(release.wait(4))
            raise ChatGPTCancelled('Stopped after delivery')
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=delivered_then_waiting):
            self.start()
            self.wait_for(lambda: all(self.rt.store.settings(self.cid, {})[1].values()))
            self.post(self.base+'/stop')
            self.assertTrue(self.rt.state(self.cid)['settings_locked'])
            self.assertEqual(self.client.put(self.base+'/settings', headers=self.headers, json=self.config).status_code, 409)
            release.set()
            self.wait_for(lambda: not self.rt.state(self.cid)['settings_locked'])
        before = len(self.calls)
        with patch('web_api.realtime_chat.chatgpt.open_new_chatgpt_tab') as opener:
            self.start()
            for _ in range(3):
                self.due()
                time.sleep(.3)
            opener.assert_not_called()
        self.assertEqual(len(self.calls), before)
        self.add_line('Only this new transcript')
        self.due()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        self.assertEqual(len(self.calls), before+2)
        self.assertEqual({c[0] for c in self.calls[-2:]}, {'actions-tab','summary-tab'})
        for _, prompt, _, fresh in self.calls[-2:]:
            self.assertIn('Only this new transcript', prompt)
            self.assertNotIn('First new transcript', prompt)
            self.assertFalse(fresh)

    def test_cancel_before_delivery_keeps_transcript_pending(self):
        entered = threading.Event()
        def unsent(*args, **kwargs):
            entered.set()
            self.assertTrue(kwargs['cancel_event'].wait(4))
            raise ChatGPTCancelled('Not sent')
        with patch('web_api.realtime_chat.chatgpt.ask', side_effect=unsent):
            self.start()
            self.assertTrue(entered.wait(3))
            self.post(self.base+'/stop')
            self.wait_for(lambda: not self.rt.state(self.cid)['settings_locked'])
        self.assertEqual(self.rt.store.settings(self.cid, {})[1], {'actions':{}, 'summary':{}})
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        self.assertTrue(all('First new transcript' in c[1] for c in self.calls))

    def test_history_pagination_keeps_older_chat_and_latest_actions_accessible(self):
        self.rt.store.save(self.cid, self.config)
        first = self.rt.store.create(self.cid, 'chat', 'Old question')
        raw = r'Old answer: \(x^2\) and `\(literal\)`'
        self.rt.store.update(first, 'done', raw)
        action = self.rt.store.create(self.cid, 'actions')
        self.rt.store.update(action, 'done', json.dumps(parse_actions('{"actions":[{"label":"Old action","prompt":"Old prompt"}]}')))
        with self.service.store._connect() as db:
            db.executemany("INSERT INTO realtime_chat_events(conversation_id,kind,status,answer,created_at) VALUES(?, 'summary', 'done', 'Summary', '2026-01-01')",
                           [(self.cid,)] * 201)
        state = self.client.get(self.base).json()
        self.assertEqual(len(state['events']), 200)
        self.assertEqual(state['actions'][0]['label'], 'Old action')
        earlier = self.client.get(self.base+'/history', params={'before':state['events'][0]['id']}).json()
        self.assertEqual(earlier[0]['answer'], raw)
        self.assertEqual(earlier[0]['markdown'], r'Old answer: $x^2$ and `\(literal\)`')
        self.assertNotIn('markdown', self.rt.store.history(self.cid, before=first+1)[0])
        self.assertEqual(len(earlier), 3)

    def test_partial_tab_preparation_preserves_new_tab_and_resets_its_cursor(self):
        self.rt.store.save(self.cid, {**self.config,'selected_tab':'','summary_tab':''})
        with self.service.store._connect() as db:
            db.execute("UPDATE realtime_chat_settings SET actions_cursor=? WHERE conversation_id=?",
                       (json.dumps({'origin':'old-tab-origin','offset':50}), self.cid))
        with patch('web_api.realtime_chat.chatgpt.open_new_chatgpt_tab', side_effect=[tab('replacement'), ValueError('Second tab unavailable'), tab('summary-tab')]) as opened:
            response = self.post(self.base+'/start', {**self.config,'selected_tab':'','summary_tab':''})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['running'])
            self.wait_for(lambda: self.failed('summary') and self.done('actions'))
            self.assertEqual(self.retry('summary').status_code, 202)
            self.wait_for(lambda: self.done('summary'))
        saved, _ = self.rt.store.settings(self.cid, {})
        self.assertEqual(saved['selected_tab'], 'replacement')
        self.assertEqual(saved['summary_tab'], 'summary-tab')
        self.assertEqual(opened.call_count, 3)

    def test_export_import_preserves_history_attachments_and_resets_device_tabs(self):
        self.config.update(power=2, reply_power=-1, summary_power=0,
            actions_template='Exported actions', actions_prompt='EXPORTED ACTIONS: return "actions" JSON',
            summary_template='Exported summary', summary_prompt='EXPORTED SUMMARY: decisions only')
        self.start()
        self.wait_for(lambda: self.done('actions') and self.done('summary'))
        uploaded = self.client.post(f'/api/conversations/{self.cid}/files', headers=self.headers,
            files={'file':('test.png', b'fake image', 'image/png')}).json()
        self.post(self.base+'/messages', {'message':'Question with image', 'files':[uploaded['path']]})
        self.wait_for(lambda: self.done('chat'))
        self.post(self.base+'/stop')
        self.wait_for(lambda: not any(self.rt.busy.values()))
        chat, = self.done('chat')
        research = f'/api/conversations/{self.cid}/research'
        link = f"{research}/import-realtime/{chat['id']}"
        root = self.post(link).json()
        self.assertEqual((root['question'], root['answer']), ('Question with image', chat['answer']))
        self.assertEqual(root['response_tab_title'], 'Realtime ChatGPT')
        self.assertEqual(root['response_conversation_url'], 'https://chatgpt.com/c/test')
        self.assertEqual(root['response_position'], 2)
        self.assertEqual(self.post(link).json()['id'], root['id'])
        detail = f"{research}/{root['id']}"
        self.assertEqual(self.client.get(detail).json()['attachments'][0]['name'], uploaded['path'].rsplit('/', 1)[-1])
        self.assertEqual(self.client.get(detail + '/attachments/0').content, b'fake image')
        bundle = self.root / 'realtime.zip'
        export_conversation(self.service, self.cid, bundle)
        imported = import_conversation(self.service, bundle)
        state = self.rt.state(imported.id)
        self.assertFalse(state['running'])
        self.assertEqual(state['config']['selected_tab'], '')
        self.assertEqual(state['config']['summary_tab'], '')
        self.assertEqual((state['config']['power'], state['config']['reply_power'], state['config']['summary_power']), (2, -1, 0))
        for key in ('actions_template', 'actions_prompt', 'summary_template', 'summary_prompt'):
            self.assertEqual(state['config'][key], self.config[key])
        chat = next(e for e in state['events'] if e['kind']=='chat')
        self.assertEqual(chat['answer'], 'Answer to the question')
        self.assertEqual(self.service.file_path(imported.id, chat['files'][0]).read_bytes(), b'fake image')
        self.assertEqual(state['actions'][0]['label'], 'Explain')
        imported_root, = self.service.research.store.list(imported.id)
        self.assertNotEqual(imported_root['id'], root['id'])
        self.assertEqual(imported_root['source_realtime_event_id'], chat['id'])
        imported_research = f'/api/conversations/{imported.id}/research'
        self.assertEqual(self.post(f"{imported_research}/import-realtime/{chat['id']}").json()['id'], imported_root['id'])
        self.assertEqual(self.client.get(f"{imported_research}/{imported_root['id']}/attachments/0").content, b'fake image')

    def test_research_import_requires_a_completed_reply_in_the_same_conversation(self):
        reply = self.rt.store.create(self.cid, 'chat', 'Question')
        research = f'/api/conversations/{self.cid}/research/import-realtime'
        self.assertEqual(self.post(f'{research}/{reply}').status_code, 400)
        self.rt.store.update(reply, 'done', '  ')
        self.assertEqual(self.post(f'{research}/{reply}').status_code, 400)
        summary = self.rt.store.create(self.cid, 'summary')
        self.rt.store.update(summary, 'done', 'A summary')
        self.assertEqual(self.post(f'{research}/{summary}').status_code, 400)
        self.rt.store.update(reply, 'done', 'Answer')
        other = self.post('/api/conversations', {'title': 'Other'}).json()['id']
        self.assertEqual(self.post(f'/api/conversations/{other}/research/import-realtime/{reply}').status_code, 400)
