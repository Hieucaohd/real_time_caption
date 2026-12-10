import json
import subprocess
import sys
import threading
import time
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.parse import unquote

import test_web_api as fixtures
from caption.research_store import ResearchStore
from caption.settings import Settings
from caption.shared_access import BusyError


class ResearchTests(unittest.TestCase):
    tearDown = fixtures.WebApiTests.tearDown
    post = fixtures.WebApiTests.post

    def setUp(self):
        fixtures.WebApiTests.setUp(self)
        self.store = self.service.research.store
        self.service.store.add_message(self.cid, 'user', 'You', 'Original question')
        self.mid = self.service.store.add_message(self.cid, 'bot', 'ChatGPT', 'Root explains alpha, beta, gamma and delta.')
        self.base = f'/api/conversations/{self.cid}/research'
        self.root_node = self.post(self.base + '/import', {'message_id': self.mid}).json()

    def child(self, parent=None, **kwargs):
        payload = {'questions': ['Explain alpha'], 'config': {'selected_tab': 'research-tab', 'power': 2}, **kwargs}
        response = self.post(self.base + '/' + (parent or self.root_node['id']) + '/children', payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def wait_nodes(self, nodes, status='done'):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            results = [self.store.get(self.cid, n['id']) for n in nodes]
            if all(n['status'] == status for n in results):
                return results
            time.sleep(.02)
        self.fail(str([(n['status'], n['detail']) for n in results]))

    def test_saved_defaults_persist_without_changing_chat_or_queued_nodes(self):
        self.service.busy = True
        queued = self.child()[0]
        original = self.store.get(self.cid, queued['id'])['config']
        chat_settings = Settings.load()
        url = '/api/research/defaults'
        defaults = self.client.get(url).json()
        self.assertEqual(defaults['ancestor_depth'], 0)
        config = dict(selected_tab='saved-tab', prompt='v1 - default', power=0,
                      attach_transcript=True, attach_history=True, max_lines=17,
                      screenshot=False, new_chat=False)
        response = self.client.put(url, json=config, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), config)
        self.assertEqual(self.client.get(url).json(), {**defaults, **config})
        self.assertEqual(ResearchStore(self.service.store).defaults(), {**defaults, **config})
        self.assertEqual(Settings.load(), chat_settings)
        self.assertEqual(self.store.get(self.cid, queued['id'])['config'], original)
        self.assertEqual(self.client.put(url, json={**config, 'question': 'private draft'}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.put(url, json={**config, 'power': 9}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.get(url).json(), {**defaults, **config})

    def test_child_names_persist_and_blank_names_fall_back_to_question(self):
        self.service.busy = True
        questions = ['Explain alpha in detail', 'Explain beta', 'Explain gamma']
        nodes = self.child(questions=questions, titles=['  Alpha overview  ', '   '])
        reopened = ResearchStore(self.service.store)
        saved = [reopened.get(self.cid, node['id'], private=True) for node in nodes]
        self.assertEqual([node['title'] for node in saved], ['Alpha overview', 'Explain beta', 'Explain gamma'])
        self.assertEqual([node['question'] for node in saved], questions)
        self.assertEqual(saved[0]['request']['prompt'], 'Question: Explain alpha in detail')
        response = self.post(self.base + '/' + self.root_node['id'] + '/children', {
            'questions': ['Question'], 'titles': ['x' * 101], 'config': {'selected_tab': 'existing'},
        })
        self.assertEqual(response.status_code, 422)

    def test_manual_children_save_raw_answers_and_marks_without_ai(self):
        settings = Settings.load()
        settings.chatgpt_login_status = 'signed_out'
        settings.llm_provider = 'openrouter'
        settings.openrouter_api_key = ''
        settings.save()
        root_id = self.root_node['id']
        path = f'{self.base}/{root_id}/manual-child'
        raw_answer = '    code with indentation\n\n**An answer** with \\(x^2\\).  \n'
        mark = dict(start=14, end=19, text='alpha')
        payload = {'title': ' ', 'question': '  What is alpha?\nMore context.', 'answer': raw_answer,
                   'excerpt': 'alpha', 'parent_reading_mark': mark}
        self.assertEqual(self.client.post(path, json=payload).status_code, 403)
        self.assertEqual(self.post(path, {**payload, 'answer': ' \n '}).status_code, 422)
        self.assertEqual(self.post(path, {**payload, 'excerpt': ''}).status_code, 422)
        with patch('web_api.research.llm.ask') as ask:
            response = self.post(path, payload)
            self.assertEqual(response.status_code, 201, response.text)
            node = response.json()
            self.assertEqual(node['title'], 'What is alpha?')
            self.assertEqual(node['question'], 'What is alpha?\nMore context.')
            self.assertEqual(node['answer'], raw_answer)
            self.assertEqual(node['status'], 'done')
            self.assertEqual(node['config'], {'manual': True})
            self.assertEqual(node['parent_id'], root_id)
            self.assertEqual(node['root_id'], root_id)
            again = self.post(f"{self.base}/{node['id']}/manual-child", {
                'title': '  Named child  ', 'question': 'Follow-up', 'answer': 'Another answer',
            })
            self.assertEqual(again.status_code, 201, again.text)
            self.assertEqual(again.json()['title'], 'Named child')
            self.assertEqual(again.json()['root_id'], root_id)
            self.assertIsNone(self.store.next_queued())
            ask.assert_not_called()
        reopened = ResearchStore(self.service.store)
        self.assertEqual(reopened.branch_marks(self.cid, root_id)[0]['mark'], mark)
        self.assertEqual(reopened.get(self.cid, root_id)['reading_mark'], mark)
        self.assertEqual(reopened.get(self.cid, node['id'])['answer'], raw_answer)
        other = self.post('/api/conversations', {'title': 'Other'}).json()['id']
        self.assertEqual(self.post(f'/api/conversations/{other}/research/{root_id}/manual-child', payload).status_code, 404)

        package = self.client.get(f'/api/conversations/{self.cid}/export')
        self.assertEqual(package.status_code, 200, package.text if not package.is_success else '')
        imported = self.client.post('/api/conversations/import', headers=self.headers,
                                    files={'file': ('conversation.zip', package.content, 'application/zip')})
        self.assertEqual(imported.status_code, 200, imported.text)
        imported_cid = imported.json()['id']
        copied = next(n for n in reopened.list(imported_cid) if n['title'] == 'What is alpha?')
        self.assertEqual(copied['status'], 'done')
        self.assertEqual(copied['answer'], raw_answer)
        self.assertTrue(copied['config']['manual'])
        self.assertEqual(reopened.branch_marks(imported_cid, copied['parent_id'])[0]['id'], copied['id'])

    def test_export_research_answer_uses_current_node_content_and_title(self):
        from docx import Document

        answer = '# Công thức\n\n**Kết quả** với $x^2$.\n\n| A | B |\n| --- | --- |\n| Một | Hai |\n'
        parent = self.root_node['id']
        node = self.post(f'{self.base}/{parent}/manual-child', {
            'question': 'Private question', 'title': 'Định lý Fermat', 'answer': answer, 'excerpt': 'Parent excerpt',
        }).json()
        path = f"{self.base}/{node['id']}/export"
        for format in ('md', 'docx', 'pdf'):
            with self.subTest(format=format):
                result = self.client.get(path, params={'format': format})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(unquote(result.headers['content-disposition']),
                                 f"attachment; filename*=UTF-8''Định lý Fermat.{format}")
                if format == 'md':
                    self.assertEqual(result.text, answer)
                elif format == 'docx':
                    document = Document(BytesIO(result.content))
                    text = '\n'.join(p.text for p in document.paragraphs)
                    self.assertIn('Kết quả', text)
                    self.assertNotIn('Private question', text)
                    self.assertNotIn('Parent excerpt', text)
                    self.assertEqual(document.tables[0].cell(1, 1).text, 'Hai')
                    self.assertEqual(len(document.inline_shapes), 1)
                else:
                    self.assertTrue(result.content.startswith(b'%PDF-'))

        self.store.update(self.cid, node['id'], title='CON.txt')
        self.assertEqual(self.client.get(path).headers['content-disposition'], 'attachment; filename="_CON.txt.md"')
        self.assertEqual(self.client.get(path, params={'format': 'zip'}).status_code, 400)
        other = self.post('/api/conversations', {'title': 'Other'}).json()['id']
        self.assertEqual(self.client.get(f"/api/conversations/{other}/research/{node['id']}/export").status_code, 404)
        self.store.update(self.cid, node['id'], status='error')
        self.assertEqual(self.client.get(path).status_code, 404)
        self.store.update(self.cid, node['id'], status='done', answer=' \n')
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_tab_modes_persist_and_reject_unknown_modes(self):
        self.service.busy = True
        url = '/api/research/defaults'
        defaults = self.client.get(url).json()
        for mode in ('new', 'branch', 'existing'):
            config = {'selected_tab': 'prepared-tab', 'tab_mode': mode, 'new_chat': False}
            response = self.client.put(url, json=config, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(ResearchStore(self.service.store).defaults(), {**defaults, **config})
            node = self.child(config=config)[0]
            saved = self.store.get(self.cid, node['id'])['config']
            self.assertEqual(saved['tab_mode'], mode)
            self.assertEqual(saved['selected_tab'], 'prepared-tab')
            self.assertFalse(saved['new_chat'])
        response = self.client.put(url, json={'tab_mode': 'both'}, headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(url).json()['tab_mode'], 'existing')

    def test_import_is_idempotent_snapshot_and_scoped_to_conversation(self):
        again = self.post(self.base + '/import', {'message_id': self.mid}).json()
        self.assertEqual(again['id'], self.root_node['id'])
        self.assertEqual(again['question'], 'Original question')
        self.service.store.update_message_content(self.cid, self.mid, 'Edited later')
        self.assertIn('Root explains', self.store.get(self.cid, again['id'])['answer'])
        other = self.post('/api/conversations', {'title':'Other'}).json()['id']
        self.assertEqual(self.post(f'/api/conversations/{other}/research/import', {'message_id':self.mid}).status_code, 400)
        self.assertEqual(self.client.get(f'/api/conversations/{other}/research/{again["id"]}').status_code, 404)
        self.assertNotIn('request', again)

    def test_four_siblings_queue_and_continue_selected_conversation_with_chat_prompt(self):
        started, release = threading.Event(), threading.Event()
        prompts, concurrent = [], []
        def answer(prompt, attachments, on_status, **kwargs):
            concurrent.append(1)
            self.assertEqual(len(concurrent), 1)
            self.assertFalse(kwargs['new_chat'])
            self.assertEqual(kwargs['selected_tab'], 'research-tab')
            self.assertEqual(kwargs['power'], 2)
            prompts.append(prompt)
            kwargs['on_partial']('Working answer')
            started.set()
            release.wait(4)
            concurrent.pop()
            return 'Answer to ' + prompt
        with patch('web_api.research.chatgpt.ask', side_effect=answer):
            first = self.child(questions=['Branch question A'])
            self.assertTrue(started.wait(3))
            detail = self.client.get(self.base + '/' + first[0]['id']).json()
            self.assertEqual(detail['partial'], 'Working answer')
            self.assertEqual(self.store.get(self.cid, first[0]['id'])['partial'], 'Working answer')
            rest = self.child(questions=['Branch question B', 'Branch question C', 'Branch question D'])
            self.assertEqual([n['status'] for n in rest], ['queued'] * 3)
            release.set()
            self.wait_nodes(first + rest)
        self.assertEqual(len(prompts), 4)
        for index, prompt in enumerate(prompts):
            self.assertEqual(prompt, 'Question: Branch question ' + 'ABCD'[index])
            for sibling in 'ABCD':
                self.assertEqual('Branch question '+sibling in prompt, sibling == 'ABCD'[index])
        self.assertEqual(len(self.service.store.messages(self.cid)), 2)

    def test_grandchild_does_not_inject_ancestor_prompt_or_instructions(self):
        with patch('web_api.research.chatgpt.ask', side_effect=['Alpha answer unique', 'Sibling answer hidden', 'Deeper answer'] ) as ask:
            nodes = self.child(questions=['Alpha detail', 'Beta detail'])
            self.wait_nodes(nodes)
            child = self.child(parent=nodes[0]['id'], questions=['Deeper alpha'], excerpt='Alpha answer unique')
            self.wait_nodes(child)
            prompt = ask.call_args.args[0]
            self.assertEqual(prompt, 'Question: Deeper alpha')
            self.assertFalse(ask.call_args.kwargs['new_chat'])
            self.assertNotIn('Sibling answer hidden', prompt)
            self.assertNotIn('Beta detail', prompt)
            self.assertEqual(self.store.get(self.cid, child[0]['id'])['root_id'], self.root_node['id'])

    def test_queue_snapshots_files_settings_and_survives_rename(self):
        self.service.busy = True
        upload = self.client.post(f'/api/conversations/{self.cid}/files', headers=self.headers, files={'file':('notes.txt',b'Frozen notes')}).json()
        nodes = self.child(files=[upload['path']])
        config = Settings.load(); config.research_power = 0; config.save()
        self.service.file_path(self.cid, upload['path']).write_text('Changed after queue')
        self.service.store.rename(self.cid, 'Renamed before send')
        with patch('web_api.research.chatgpt.ask', return_value='Saved') as ask:
            self.service.busy = False
            self.wait_nodes(nodes)
            self.assertEqual(ask.call_args.kwargs['power'], 2)
            self.assertEqual(ask.call_args.args[1][0].read_text(), 'Frozen notes')

    def test_cancel_queued_does_not_send_and_retry_reuses_node(self):
        self.service.busy = True
        node = self.child()[0]
        self.post(self.base+'/'+node['id']+'/cancel')
        with patch('web_api.research.chatgpt.ask', return_value='Retry answer') as ask:
            self.service.busy = False
            self.wait_nodes([node], 'cancelled')
            response=self.post(self.base+'/'+node['id']+'/retry',{'selected_tab':'replacement-tab'})
            self.assertEqual(response.status_code,200)
            self.wait_nodes([node])
            self.assertEqual(ask.call_count,1)
            self.assertEqual(ask.call_args.kwargs['selected_tab'],'replacement-tab')
        self.assertEqual(len(self.store.list(self.cid)),2)

    def test_active_cancellation_and_provider_error_are_not_auto_retried(self):
        started=threading.Event()
        def answer(*args,**kwargs):
            started.set()
            kwargs['cancel_event'].wait(4)
            raise RuntimeError('Stopped provider')
        with patch('web_api.research.chatgpt.ask',side_effect=answer) as ask:
            node=self.child()[0]
            self.assertTrue(started.wait(3))
            self.post(self.base+'/'+node['id']+'/cancel')
            self.wait_nodes([node],'cancelled')
            self.assertEqual(ask.call_count,1)
        with patch('web_api.research.chatgpt.ask',side_effect=RuntimeError('Provider failed')) as ask:
            node=self.child()[0]
            self.wait_nodes([node],'error')
            self.assertEqual(ask.call_count,1)
            self.assertIsNone(self.store.next_queued())

    def test_native_chrome_lock_keeps_branch_queued_until_available(self):
        with patch('web_api.research.chatgpt.ask',side_effect=[BusyError('Native is sending'),'Answer']) as ask:
            node=self.child()[0]
            self.wait_nodes([node])
            self.assertEqual(ask.call_count,2)

    def test_restart_marks_abandoned_work_for_manual_retry(self):
        self.service.busy=True
        nodes=self.child(questions=['Queued', 'Interrupted'])
        self.store.update(self.cid,nodes[1]['id'],status='working')
        recovered=ResearchStore(self.service.store)
        self.assertEqual(recovered.get(self.cid,nodes[1]['id'])['status'],'interrupted')
        self.assertEqual(recovered.get(self.cid,nodes[0]['id'])['status'],'queued')
        self.assertTrue(recovered.get(self.cid,nodes[0]['id'],private=True)['request']['prompt'])

    def test_noncompleted_parent_and_invalid_questions_are_rejected(self):
        self.service.busy=True
        node=self.child()[0]
        body={'questions':['Nested'],'config':{'selected_tab':'tab'}}
        self.assertEqual(self.post(self.base+'/'+node['id']+'/children',body).status_code,400)
        for questions in ([],[' '],['x']*21):
            self.assertEqual(self.post(self.base+'/'+self.root_node['id']+'/children',{'questions':questions}).status_code,422)
        self.assertEqual(self.client.patch(self.base+'/'+node['id'],json={'understood':True},headers=self.headers).status_code,400)
        response=self.client.patch(self.base+'/'+self.root_node['id'],json={'understood':True,'title':'I understand'},headers=self.headers)
        self.assertTrue(response.json()['understood'])

    def test_screenshot_is_captured_once_when_batch_is_enqueued(self):
        self.service.busy=True
        def capture(folder):
            path=folder/'screen.png'; path.write_bytes(b'image'); return path
        with patch('web_api.screen.capture',side_effect=capture) as shot:
            nodes=self.child(questions=['A','B'],config={'selected_tab':'tab','screenshot':True})
            self.assertEqual(shot.call_count,1)
        for node in nodes:
            request=self.store.get(self.cid,node['id'],private=True)['request']
            self.assertTrue(request['attachments'][0].endswith('screen.png'))

    def test_ancestor_context_is_not_automatically_attached(self):
        self.service.busy=True
        text='Full context. '*6000+'END_OF_ROOT'
        self.store.update(self.cid,self.root_node['id'],answer=text)
        node=self.child()[0]
        request=self.store.get(self.cid,node['id'],private=True)['request']
        self.assertEqual(request['prompt'], 'Question: Explain alpha')
        self.assertEqual(request['attachments'], [])

    def test_shared_chat_defaults_and_prompt_are_frozen_in_database(self):
        from caption import prompt_versions
        self.service.busy = True
        version = prompt_versions.save_new_version('Custom {message}', 'shared', prompt_versions.CHAT_DIR)
        settings = Settings.load()
        settings.chat_prompt = version
        settings.chatgpt_selected_tab = 'chat-default-tab'
        settings.chat_chatgpt_power = 1
        settings.chat_max_lines = 42
        settings.research_instructions = 'Old instructions must be ignored'
        settings.save()
        node = self.child(config={})[0]
        saved = self.store.get(self.cid, node['id'], private=True)
        self.assertEqual(saved['config']['prompt'], version)
        self.assertEqual(saved['config']['selected_tab'], 'chat-default-tab')
        self.assertEqual(saved['config']['power'], 1)
        self.assertEqual(saved['config']['max_lines'], 42)
        self.assertEqual(saved['request']['prompt'], 'Custom Explain alpha')
        prompt_versions.update_version(version, 'Changed {message}', prompt_versions.CHAT_DIR)
        with patch('web_api.research.chatgpt.ask', return_value='Saved') as ask:
            self.service.busy = False
            self.wait_nodes([node])
            self.assertEqual(ask.call_args.args[0], 'Custom Explain alpha')
            self.assertFalse(ask.call_args.kwargs['new_chat'])

    def test_new_chat_only_when_explicitly_enabled_and_retry_keeps_choice(self):
        with patch('web_api.research.chatgpt.ask', side_effect=RuntimeError('Failed')) as ask:
            node = self.child(config={'selected_tab': 'tab', 'new_chat': True})[0]
            self.wait_nodes([node], 'error')
            self.assertTrue(ask.call_args.kwargs['new_chat'])
        with patch('web_api.research.chatgpt.ask', return_value='Retried') as ask:
            self.post(self.base + '/' + node['id'] + '/retry')
            self.wait_nodes([node])
            self.assertTrue(ask.call_args.kwargs['new_chat'])

    def test_pasted_image_skips_auto_screenshot_and_history_is_snapshotted(self):
        from pathlib import Path
        self.service.busy = True
        image = self.client.post(f'/api/conversations/{self.cid}/files', headers=self.headers,
            files={'file': ('pasted.png', b'pasted image', 'image/png')}).json()
        with patch('web_api.screen.capture') as capture:
            node = self.child(files=[image['path']], config={
                'selected_tab': 'tab', 'screenshot': True, 'attach_history': True})[0]
            capture.assert_not_called()
        request = self.store.get(self.cid, node['id'], private=True)['request']
        self.assertEqual(len(request['attachments']), 2)
        self.assertEqual(Path(request['attachments'][0]).read_bytes(), b'pasted image')
        self.assertIn('Original question', Path(request['attachments'][1]).read_text(encoding='utf-8'))
        with self.service.store._connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM research_node_assets WHERE node_id=?', (node['id'],)).fetchone()[0], 2)

    def test_database_restores_attachments_after_cache_files_are_lost(self):
        from pathlib import Path
        self.service.busy=True
        upload=self.client.post(f'/api/conversations/{self.cid}/files',headers=self.headers,
                               files={'file':('notes.txt',b'Database owns this content')}).json()
        nodes=self.child(questions=['First branch','Second branch'],files=[upload['path']])
        cached=Path(self.store.get(self.cid,nodes[0]['id'],private=True)['request']['attachments'][0])
        cached.unlink()
        self.service.file_path(self.cid,upload['path']).unlink()
        with self.service.store._connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM research_assets').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM research_node_assets').fetchone()[0],2)
        def answer(prompt,files,*args,**kwargs):
            self.assertEqual(files[0].read_bytes(),b'Database owns this content')
            self.assertNotEqual(files[0],cached)
            return 'Restored answer'
        with patch('web_api.research.chatgpt.ask',side_effect=answer):
            self.service.busy=False
            self.wait_nodes(nodes)

    def test_stream_progress_survives_new_process_and_recovery(self):
        self.service.busy=True
        node=self.child(excerpt='Selected text')[0]
        self.assertTrue(self.store.claim(self.cid,node['id']))
        self.store.progress(self.cid,node['id'],partial='Durable partial answer',detail='Still generating')
        script="import sqlite3,json,sys; c=sqlite3.connect(sys.argv[1]); c.row_factory=sqlite3.Row; print(json.dumps(dict(c.execute('SELECT * FROM research_nodes WHERE id=?',(sys.argv[2],)).fetchone())))"
        result=subprocess.run([sys.executable,'-c',script,str(self.service.store.db_path),node['id']],capture_output=True,text=True,check=True)
        persisted=json.loads(result.stdout)
        self.assertEqual(persisted['partial'],'Durable partial answer')
        self.assertEqual(persisted['excerpt'],'Selected text')
        self.assertEqual(json.loads(persisted['config'])['power'],2)
        with patch('caption.research_store.process_alive',return_value=False):
            recovered=ResearchStore(self.service.store)
        saved=recovered.get(self.cid,node['id'])
        self.assertEqual(saved['status'],'interrupted')
        self.assertEqual(saved['partial'],'Durable partial answer')

    def test_legacy_attachment_paths_are_backfilled_into_database(self):
        from pathlib import Path
        self.service.busy=True
        node=self.child()[0]
        path=self.root/'legacy.txt';path.write_bytes(b'Legacy snapshot')
        with self.service.store._connect() as db:
            db.execute('UPDATE research_nodes SET request=? WHERE id=?',
                       (json.dumps({'prompt':'Old prompt','attachments':[str(path)]}),node['id']))
        recovered=ResearchStore(self.service.store)
        path.unlink()
        files=recovered.restore_attachments(self.cid,node['id'],self.root/'restored')
        self.assertEqual(files[0].read_bytes(),b'Legacy snapshot')
        self.assertEqual(files[0].name,'legacy.txt')
        self.assertTrue(recovered.get(self.cid,node['id'],private=True)['request']['assets_in_database'])

    def test_missing_asset_rolls_back_node_and_asset_insertion(self):
        self.service.busy=True
        good=self.root/'good.txt';good.write_bytes(b'Valid file')
        child={'id':'atomic-node','title':'Atomic','question':'Do not partially save', 'excerpt':'',
               'config':{},'request':{'prompt':'Prompt','attachments':[str(good),str(self.root/'missing.txt')]}}
        with self.assertRaises(FileNotFoundError):
            self.store.add_children(self.cid,self.root_node,[child])
        self.assertEqual(len(self.store.list(self.cid)),1)
        with self.service.store._connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM research_assets').fetchone()[0],0)


if __name__ == '__main__':
    unittest.main()
