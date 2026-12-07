"""Durable branch queue using Chat prompts and the selected Chrome conversation."""
from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from datetime import datetime

from caption import chatgpt, paths, prompt_versions
from caption.research_store import ResearchStore
from caption.settings import Settings
from caption.shared_access import BusyError, ProcessLock
from caption.transcript_export import last_lines
from . import llm

log = logging.getLogger(__name__)


class Research:
    def __init__(self, service):
        self.service = service
        self.store = ResearchStore(service.store)
        self.stop = threading.Event()
        self.active = {}  # node ID -> (selected tab, worker); guarded by service.lock
        self.retry_after = {}
        self.thread = threading.Thread(target=self.work, daemon=True, name='branch-research')
        self.thread.start()

    def children(self, cid, pid, payload):
        with self.service.lock, ProcessLock(paths.CACHE_DIR / 'research-prepare.lock'):
            parent = self.store.get(cid, pid)
            lan_guest = bool(payload.get('_lan_guest'))
            if lan_guest and parent['hidden']:
                raise KeyError(pid)
            if parent['status'] != 'done':
                raise ValueError('Wait for the parent answer before creating its children.')
            settings = self.service.llm_settings(cid, 'research')
            settings.require_llm()
            target = settings.llm_target()
            api_provider = target['provider'] != 'chatgpt'
            if payload.get('files'):
                settings.require_llm_attachments()
            config = dict(selected_tab=settings.chatgpt_selected_tab,
                          power=settings.chat_chatgpt_power, attach_transcript=False,
                          max_lines=settings.chat_max_lines, screenshot=settings.chat_screenshot,
                          attach_history=settings.chat_attach_history, prompt=settings.chat_prompt,
                          new_chat=False, ancestor_depth=0)
            config.update(self.store.defaults())
            config.update(payload.get('config', {}))
            config.pop('batch_questions', None)
            if lan_guest:
                config.update(lan_guest=True, selected_tab='', screenshot=False, attach_transcript=False,
                              attach_history=False, new_chat=False, ancestor_depth=0, tab_mode='existing')
            if api_provider:
                config.update(llm=target, selected_tab='', new_chat=False, screenshot=False, tab_mode='existing')
            elif not settings.llm_attachments_allowed:
                config.update(attach_transcript=False, attach_history=False, screenshot=False)
            if not api_provider and not config['selected_tab'] and not lan_guest:
                raise ValueError('Chọn tab ChatGPT cho nghiên cứu trước khi xếp hàng.')
            version = prompt_versions.resolve(config['prompt'], prompt_versions.CHAT_DIR)
            if not version:
                raise ValueError('No prompt version found.')
            config['prompt'] = version
            depth = config['ancestor_depth']
            if type(depth) is not int or not -1 <= depth <= 10000:
                raise ValueError('Số cấp ngữ cảnh tổ tiên không hợp lệ.')
            ancestors = self.store.ancestry(cid, pid) if depth else []
            if depth > 0:
                ancestors = ancestors[-depth:]
            if any(node['status'] != 'done' for node in ancestors):
                raise ValueError('Chờ các câu trả lời trong ngữ cảnh tổ tiên hoàn tất trước khi đính kèm.')
            transcript = self.service.transcript_for(cid)
            # Freeze files when queued, so later renames/edits do not change a branch or its retry.
            folder = paths.CACHE_DIR / 'research' / uuid.uuid4().hex
            folder.mkdir(parents=True, exist_ok=True)
            attachments = []
            for index, name in enumerate(payload.get('files', [])):
                original = self.service.file_path(cid, name)
                archived_file = folder / f'{index}_{original.name}'
                shutil.copy2(original, archived_file)
                attachments.append(str(archived_file))
            if config['screenshot'] and not any(
                self.service.file_path(cid, name).suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp')
                for name in payload.get('files', [])
            ):
                from .screen import capture
                attachments.append(str(capture(folder)))
            upload = None
            inline_context = ''
            if lan_guest:
                inline_context = '\n\nCặp hỏi đáp ở node cha:\n' + (parent['question'] + '\n\n' + parent['answer'])[-12000:]
            if config['attach_transcript'] and (transcript.has_text or not api_provider):
                if not transcript.has_text:
                    raise ValueError('Cuộc hội thoại chưa có transcript. Tắt đính kèm transcript hoặc ghi nội dung trước.')
                if api_provider:
                    inline_context += '\n\n<transcript>\n' + last_lines(transcript.read_text(), config['max_lines']) + '\n</transcript>'
                else:
                    original = transcript.snapshot(config['max_lines'])
                    upload = folder / original.name
                    shutil.copy2(original, upload)
                    attachments.append(str(upload))
            if config['attach_history']:
                if api_provider:
                    history = self.service.store.chat_context_path(cid)
                    if history and history.is_file():
                        inline_context += '\n\n<lich_su_chat>\n' + history.read_text(encoding='utf-8') + '\n</lich_su_chat>'
                else:
                    history = self.service.store.chat_context_snapshot(cid)
                    if history:
                        archived_history = folder / history.name
                        shutil.copy2(history, archived_history)
                        attachments.append(str(archived_history))
            if api_provider and payload.get('excerpt'):
                inline_context += '\n\nĐoạn được chọn từ câu trả lời của node cha:\n' + payload['excerpt']
            if ancestors:
                sections = ['# Ngữ cảnh nghiên cứu theo nhánh',
                            'Các cặp câu hỏi và câu trả lời được chọn, theo thứ tự từ cũ nhất đến node cha.']
                for index, ancestor in enumerate(ancestors, 1):
                    sections.append(f"## {index}. {ancestor['title']}\n\n### Câu hỏi\n\n{ancestor['question']}\n\n### Câu trả lời\n\n{ancestor['answer']}")
                context = '\n\n---\n\n'.join(sections) + '\n'
                if settings.llm_attachments_allowed:
                    context_file = folder / 'research-ancestors.md'
                    context_file.write_text(context, encoding='utf-8')
                    attachments.append(str(context_file))
                else:
                    inline_context += '\n\n' + context
            prepared = []
            titles = payload.get('titles', [])
            for index, question in enumerate(payload['questions']):
                title = titles[index].strip() if index < len(titles) else ''
                prompt = chatgpt.build_prompt(upload, transcript.source, transcript.started,
                    prompt_versions.path_for(version, prompt_versions.CHAT_DIR), question)
                prompt += inline_context
                prepared.append(dict(id=uuid.uuid4().hex, title=title or question.splitlines()[0][:100], question=question,
                    excerpt=payload.get('excerpt', ''), config=config,
                    request=dict(prompt=prompt, attachments=attachments,
                                 ancestor_ids=[node['id'] for node in ancestors])))
            return self.store.add_children(cid, parent, prepared, parent_reading_mark=payload.get('parent_reading_mark'))

    def create_chatgpt_branch(self, cid, nid, return_tab=''):
        from caption.chatgpt_branch import create_branch, source_conversation_id
        with self.service.lock:
            Settings.load().require_chatgpt()
            node = self.store.get(cid, nid)
            if node['status'] != 'done':
                raise ValueError('Chờ câu trả lời của node cha hoàn tất trước khi tạo nhánh ChatGPT.')
            url, position = node['response_conversation_url'], node['response_position']
            source_conversation_id(url, position)
            if self.service.busy:
                raise BusyError('ChatGPT đang xử lý yêu cầu khác. Hãy đợi xong rồi tạo nhánh.')
            self.service.busy = True
        try:
            return create_branch(url, position, return_tab=return_tab)
        finally:
            with self.service.lock:
                self.service.busy = False

    def cancel(self, cid, nid):
        with self.service.lock:
            node = self.store.get(cid, nid)
            if node['status'] == 'queued':
                job = self.service.jobs.get('research-' + nid)
                if job:
                    self.service.update_job(job, status='cancelled')
                return self.store.update(cid, nid, status='cancelled', detail='Đã hủy trước khi gửi.')
            if node['status'] == 'working':
                cancel = self.service.job_cancel.get('research-' + nid)
                if not cancel:
                    raise BusyError('Node đang chạy ở tiến trình khác. Hủy tại cửa sổ đang xử lý node đó.')
                cancel.set()
                self.service.update_job(self.service.jobs['research-' + nid], status='cancelled', detail='Đã hủy chờ phản hồi.')
                return self.store.update(cid, nid, status='cancelled', detail='Đã hủy chờ phản hồi.')
            return self.store.get(cid, nid)

    def retry(self, cid, nid, selected_tab=None):
        with self.service.lock:
            if nid in self.active:
                raise BusyError('Đang dừng yêu cầu cũ của node. Thử lại sau giây lát.')
            node = self.store.get(cid, nid, private=True)
            if node['status'] not in ('error', 'cancelled', 'interrupted'):
                raise ValueError('Only failed, cancelled or interrupted branches can be retried.')
            config = node['config']
            target = config.get('llm', {'provider': 'chatgpt', 'model': ''})
            self.service.llm_settings(cid, 'research').require_llm(target)
            if selected_tab and target['provider'] == 'chatgpt':
                config['selected_tab'] = selected_tab
            return self.store.update(cid, nid, status='queued', detail='', partial='', config=config)

    def delete(self, cid, nid):
        with self.service.lock:
            result = self.store.delete_subtree(cid, nid)
            for node_id in result['ids']:
                jid = 'research-' + node_id
                cancel = self.service.job_cancel.get(jid)
                if cancel:
                    cancel.set()
                job = self.service.jobs.get(jid)
                if job:
                    self.service.update_job(job, status='cancelled', detail='Node đã bị xóa.', partial='')
            return result

    def work(self):
        while not self.stop.wait(.25):
            try:
                with self.service.lock:
                    if self.service.busy or self.service.closed or self.stop.is_set() or len(self.active) >= 20:
                        continue
                    self.retry_after = {tab: until for tab, until in self.retry_after.items() if until > time.monotonic()}
                    excluded = {tab for tab, _ in self.active.values() if tab} | self.retry_after.keys()
                    node = self.store.next_queued(excluded)
                    if not node or not self.store.claim(node['conversation_id'], node['id']):
                        continue
                    job = dict(id='research-' + node['id'], node_id=node['id'], conversation_id=node['conversation_id'],
                               kind='research', llm_provider=node['config'].get('llm', {}).get('provider', 'chatgpt'),
                               status='working', detail='Preparing…', partial='', error='', result=None,
                               created_at=datetime.now().isoformat(timespec='milliseconds'))
                    if node['config'].get('lan_guest'):
                        job['lan_guest'] = True
                    self.service.jobs[job['id']] = job
                    self.service.job_cancel[job['id']] = threading.Event()
                    worker = threading.Thread(target=self.run, args=(node, job), daemon=True,
                                              name='research-' + node['id'])
                    self.active[node['id']] = (node['config']['selected_tab'], worker)
                    worker.start()
            except Exception:
                log.exception('Research queue failed')

    def run(self, node, job):
        cid, nid = node['conversation_id'], node['id']
        cancel = self.service.job_cancel[job['id']]
        config, request = node['config'], node['request']
        def finish(**values):
            # Deleting a running subtree must never resurrect it when Chrome returns.
            try:
                self.store.update(cid, nid, **values)
                return True
            except KeyError:
                return False
        def progress(**values):
            with self.service.lock:
                if not cancel.is_set():
                    self.store.progress(cid, nid, **values)
                    self.service.update_job(job, **values)
        try:
            if cancel.is_set() or self.stop.is_set():
                raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
            target = config.get('llm', {'provider': 'chatgpt', 'model': ''})
            settings = Settings.load().for_llm_target(target)
            settings.require_llm(target)
            attachments = self.store.restore_attachments(cid, nid, paths.CACHE_DIR / 'research-uploads' / nid)
            if attachments:
                settings.require_llm_attachments()
            response_tab = {}
            response_source = {}
            result = llm.ask(settings, target, request['prompt'], attachments,
                lambda text: progress(detail=text),
                ollama_task=node['question'],
                new_chat=config.get('new_chat', False), selected_tab=config['selected_tab'],
                tab_name=f'{chatgpt.LAN_TAB_PREFIX}{cid}-research' if config.get('lan_guest') else 'rtc-research',
                power=None if config['power'] < 0 else config['power'], cancel_event=cancel,
                on_partial=lambda text: progress(partial=text),
                on_response_tab=lambda title: response_tab.update(title=title),
                on_response_source=response_source.update)
            with self.service.lock:
                if cancel.is_set():
                    raise chatgpt.ChatGPTCancelled(chatgpt.CANCELLED_MESSAGE)
                saved = finish(status='done', answer=result, partial='', detail='Completed',
                               response_tab_title=response_tab.get('title', ''), **response_source)
                self.service.update_job(job, status='done' if saved else 'cancelled', partial='',
                                        detail='Completed' if saved else 'Node đã bị xóa.')
                self.active.pop(nid, None)
        except BusyError:
            # This tab is busy in another worker/process. Nothing has been sent.
            with self.service.lock:
                status = 'cancelled' if cancel.is_set() or self.stop.is_set() else 'queued'
                self.retry_after[config['selected_tab']] = time.monotonic() + 1
                detail = 'Đã hủy chờ phản hồi.' if status == 'cancelled' else 'Đang chờ tab ChatGPT đã chọn sẵn sàng.'
                finish(status=status, detail=detail)
                self.service.update_job(job, status='cancelled' if status == 'cancelled' else 'waiting', detail=detail)
                self.active.pop(nid, None)
        except Exception as exc:
            with self.service.lock:
                status = 'cancelled' if cancel.is_set() or self.stop.is_set() else 'error'
                detail = 'Đã hủy chờ phản hồi.' if status == 'cancelled' else str(exc)
                source = ({'response_tab_title': exc.title, **exc.source}
                          if isinstance(exc, chatgpt.ChatGPTCopyError) else {})
                finish(status=status, detail=detail, partial=job['partial'], **source)
                self.service.update_job(job, status=status, error=str(exc), detail=detail)
                self.active.pop(nid, None)
            if isinstance(exc, chatgpt.ChatGPTLoginRequired):
                self.service.mark_chatgpt_signed_out()
        finally:
            with self.service.lock:
                if self.active.get(nid, (None, None))[1] is threading.current_thread():
                    self.active.pop(nid, None)

    def close(self):
        self.stop.set()
        with self.service.lock:
            for jid, cancel in self.service.job_cancel.items():
                if jid.startswith('research-'):
                    cancel.set()
        self.thread.join(timeout=6)
        with self.service.lock:
            workers = [worker for _, worker in self.active.values()]
        deadline = time.monotonic() + 6
        for worker in workers:
            worker.join(timeout=max(0, deadline - time.monotonic()))
