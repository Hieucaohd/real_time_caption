"""Approved LAN devices and a queue of permitted conversation actions."""
import hashlib
import json
import logging
import secrets
import threading
import time
import uuid
from collections import deque
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from caption.chatgpt_branch import source_conversation_id
from caption.settings import Settings

log = logging.getLogger(__name__)
FINISHED = {'done', 'error', 'cancelled', 'interrupted'}


class SharePermissionError(Exception):
    pass


class DeviceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60)


class DeviceApproval(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    approved: bool


class GuestAction(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    kind: Literal['chat', 'summary', 'vocab', 'research', 'open-chatgpt']
    message: str = Field(default='', max_length=20000)
    sentence: str = Field(default='', max_length=2000)
    include_transcript: bool = False
    target_id: str = Field(default='', max_length=64)
    source: Literal['message', 'node', 'event'] = 'message'


def device_digest(secret):
    if not secret or len(secret) != 43:
        raise SharePermissionError('Thiết bị chưa được duyệt.')
    return hashlib.sha256(secret.encode('utf-8')).hexdigest()


class LanInteractions:
    def __init__(self, service):
        self.service = service
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.waiting = deque()
        self.tasks = {}
        with service.store._connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS lan_share_devices (
                id TEXT PRIMARY KEY,
                share_token TEXT NOT NULL REFERENCES lan_interactive_shares(token) ON DELETE CASCADE,
                secret_hash TEXT NOT NULL UNIQUE, name TEXT NOT NULL, code TEXT NOT NULL,
                status TEXT NOT NULL, created_at REAL NOT NULL,
                UNIQUE(share_token, code)
            )''')
        self.worker = threading.Thread(target=self.work, name='caption-lan-interaction', daemon=True)
        self.worker.start()

    def register(self, token, cid, name):
        with self.lock, self.service.store._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.require_link(db, token, cid)
            codes = {row['code'] for row in db.execute('SELECT code FROM lan_share_devices WHERE share_token=?', (token,))}
            if len(codes) >= 24:
                raise ValueError('Liên kết đã đạt giới hạn thiết bị. Hãy liên hệ chủ máy.')
            code = f'{secrets.randbelow(1000000):06d}'
            while code in codes:
                code = f'{secrets.randbelow(1000000):06d}'
            secret = secrets.token_urlsafe(32)
            db.execute('INSERT INTO lan_share_devices VALUES (?,?,?,?,?,?,?)',
                       (uuid.uuid4().hex, token, device_digest(secret), name, code, 'pending', time.time()))
        return {'secret': secret, 'code': code, 'status': 'pending', 'tasks': []}

    @staticmethod
    def require_link(db, token, cid):
        if db.execute('SELECT 1 FROM lan_interactive_shares WHERE token=? AND conversation_id=? AND expires_at> ?',
                      (token, cid, time.time())).fetchone() is None:
            raise SharePermissionError('Liên kết chia sẻ đã hết hạn hoặc đã bị thu hồi.')

    def owner_devices(self, cid):
        with self.service.store._connect() as db:
            return [dict(row) for row in db.execute('''SELECT d.id,d.name,d.code,d.status FROM lan_share_devices d
                JOIN lan_interactive_shares s ON s.token=d.share_token
                WHERE s.conversation_id=? AND s.expires_at>? ORDER BY d.created_at''', (cid, time.time()))]

    def approve(self, cid, device, approved):
        with self.lock, self.service.store._connect() as db:
            updated = db.execute('''UPDATE lan_share_devices SET status=? WHERE id=? AND status<>'revoked' AND share_token=(
                SELECT token FROM lan_interactive_shares WHERE conversation_id=? AND expires_at>?)''',
                ('approved' if approved else 'revoked', device, cid, time.time()))
            if updated.rowcount != 1:
                raise KeyError(device)

    def _device(self, token, secret):
        with self.service.store._connect() as db:
            row = db.execute('''SELECT d.id,d.code,d.status FROM lan_share_devices d
                JOIN lan_interactive_shares s ON s.token=d.share_token
                WHERE s.token=? AND s.expires_at>? AND d.secret_hash=?''',
                (token, time.time(), device_digest(secret))).fetchone()
        if row is None:
            raise SharePermissionError('Thiết bị chưa được duyệt.')
        return row

    def device_status(self, token, secret):
        with self.lock:
            row = self._device(token, secret)
            tasks = [{key: task[key] for key in ('id', 'kind', 'status', 'message')}
                     for task in self.tasks.values() if task['device'] == row['id']]
            return {'code': row['code'], 'status': row['status'], 'tasks': tasks[-20:]}

    def _source(self, cid, action):
        if action.source == 'node':
            node = self.service.research.store.get(cid, action.target_id)
            if node['hidden']:
                raise KeyError(action.target_id)
            source = node
        else:
            with self.service.store._connect() as db:
                if action.source == 'message':
                    row = db.execute('''SELECT response_conversation_url,response_position FROM chat_messages
                        WHERE conversation_id=? AND id=? AND role='bot' AND kind IN ('chat','summary')''',
                        (cid, action.target_id)).fetchone()
                    source = dict(row) if row else {}
                else:
                    row = db.execute('''SELECT response_source FROM realtime_chat_events WHERE conversation_id=? AND id=?
                        AND kind IN ('chat','summary') AND status='done' ''', (cid, action.target_id)).fetchone()
                    source = json.loads(row[0]) if row else {}
        url = source.get('response_conversation_url') or ''
        position = source.get('response_position')
        source_conversation_id(url, position)
        return url, position

    def _parent(self, cid, nid):
        node = self.service.research.store.get(cid, nid)
        if node['hidden'] or node['status'] != 'done':
            raise KeyError(nid)

    def submit(self, token, cid, secret, action):
        with self.lock:
            row = self._device(token, secret)
            if row['status'] != 'approved':
                raise SharePermissionError('Thiết bị chưa được duyệt.')
            if action.kind in ('chat', 'vocab', 'research') and not action.message:
                raise ValueError('Nhập nội dung trước khi gửi.')
            if action.kind == 'research':
                self._parent(cid, action.target_id)
            elif action.kind == 'open-chatgpt':
                self._source(cid, action)
            if len(self.waiting) >= 32 or sum(task['device'] == row['id'] and task['status'] not in FINISHED
                                              for task in self.tasks.values()) >= 4:
                raise ValueError('Hàng đợi đã đầy. Hãy chờ yêu cầu hiện tại.')
            # Keep a bounded history of statuses. Completed answers live in the conversation itself.
            while len(self.tasks) >= 256:
                oldest = next((key for key, task in self.tasks.items() if task['status'] in FINISHED), None)
                if oldest is None:
                    break
                del self.tasks[oldest]
            task_id = uuid.uuid4().hex
            self.tasks[task_id] = dict(id=task_id, device=row['id'], token=token, cid=cid, action=action,
                                       kind=action.kind, status='queued', message='Đang chờ lượt trên máy chủ…')
            self.waiting.append(task_id)
            return {'id': task_id, 'kind': action.kind, 'status': 'queued'}

    def _active_device(self, task):
        with self.service.store._connect() as db:
            return db.execute('''SELECT 1 FROM lan_share_devices d JOIN lan_interactive_shares s ON s.token=d.share_token
                WHERE d.id=? AND s.token=? AND s.expires_at>? AND d.status='approved' ''',
                (task['device'], task['token'], time.time())).fetchone() is not None

    def _launch(self, cid, action):
        if action.kind == 'research':
            node, = self.service.research.children(cid, action.target_id, {'questions': [action.message], '_lan_guest': True})
            return 'node', node['id']
        if action.kind == 'open-chatgpt':
            Settings.load().require_chatgpt()
            payload = {'_response_source': self._source(cid, action)}
        else:
            payload = dict(_lan_guest=True, message=action.message, vocab_sentence=action.sentence,
                           attach_transcript=action.kind == 'summary' or action.include_transcript,
                           screenshot=False, attach_history=False, new_chat=False, save_voca=False)
        return 'job', self.service.create_job(cid, action.kind, payload, lan_guest=True)['id']

    def _wait_result(self, cid, result_type, key):
        while not self.stop.wait(.2):
            if result_type == 'node':
                try:
                    status = self.service.research.store.get(cid, key)['status']
                except KeyError:
                    return 'cancelled'
            else:
                with self.service.lock:
                    status = self.service.jobs[key]['status']
            if status in FINISHED:
                return status
        return 'cancelled'

    def work(self):
        while not self.stop.wait(.2):
            task = None
            try:
                with self.lock, self.service.lock:
                    if not self.waiting or self.service.busy or self.service.closed:
                        continue
                    task = self.tasks[self.waiting.popleft()]
                    if not self._active_device(task):
                        task.update(status='cancelled', message='Quyền thao tác đã bị thu hồi.')
                        continue
                    task.update(status='working', message='Máy chủ đang xử lý…')
                    wait_for = self._launch(task['cid'], task['action'])
                status = self._wait_result(task['cid'], *wait_for)
                message = ('Đã mở câu trả lời trên máy chủ.' if task['kind'] == 'open-chatgpt' else 'Đã hoàn tất.') if status == 'done' else 'Máy chủ chưa hoàn tất yêu cầu.'
                with self.lock:
                    task.update(status=status, message=message)
            except Exception:
                log.exception('LAN interaction failed')
                if task is not None:
                    with self.lock:
                        task.update(status='error', message='Máy chủ chưa hoàn tất yêu cầu.')

    def close(self):
        self.stop.set()
        self.worker.join(3)
