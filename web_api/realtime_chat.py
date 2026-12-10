"""Two independent ChatGPT lanes; manual questions have priority over suggestions."""
import json
import html
import logging
import re
import threading
import time
import uuid
from collections import deque

from caption import chatgpt, prompt_versions, defaults
from caption.settings import API_PROVIDERS, Settings
from caption.shared_access import BusyError
from .realtime_chat_store import RealtimeChatStore, transcript_delta, transcript_tail
from . import llm

log = logging.getLogger(__name__)
MODEL_HANDOFF_CHARS = 50
PREFERENCES = ('prompt', 'power', 'reply_power', 'summary_power', 'interval', 'screenshot',
               'chat_auto_scroll', 'summary_auto_scroll',
               'actions_prompt', 'summary_prompt', 'actions_template', 'summary_template')
LANE_KINDS = {'actions': ('actions', 'chat'), 'summary': ('summary',)}
TAB_KEYS = {'actions': 'selected_tab', 'summary': 'summary_tab'}
_JSON_SPACE_ENTITY = re.compile(r'&(?:#[xX][0-9a-fA-F]+|#\d+|[A-Za-z]+);')


def _unwrap_json_copy(text):
    """Undo Markdown hard breaks/encoded indentation only OUTSIDE JSON strings.

    ChatGPT's Copy response serializes plain displayed JSON as Markdown. Never
    globally unescape it: a prompt may intentionally contain HTML, LaTeX or paths.
    """
    result, quoted, escaped, i = [], False, False, 0
    while i < len(text):
        char = text[i]
        if quoted:
            result.append(char)
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            result.append(char)
        elif char == '\\' and text[i+1:i+2] in ('\r', '\n'):
            pass  # The following actual newline remains JSON whitespace.
        elif char == '&':
            entity = _JSON_SPACE_ENTITY.match(text, i)
            decoded = html.unescape(entity[0]) if entity else ''
            if decoded and decoded.isspace():
                result.append(' ')
                i += len(entity[0]) - 1
            else:
                result.append(char)
        else:
            result.append(' ' if char.isspace() else char)
        i += 1
    return ''.join(result)


def parse_actions(text):
    text = text.strip().lstrip('\ufeff').strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text, flags=re.I)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        try:
            value = json.loads(_unwrap_json_copy(text))
        except json.JSONDecodeError:
            raise ValueError('Không đọc được JSON gợi ý sau khi xử lý định dạng sao chép.') from None
    if not isinstance(value, dict) or not isinstance(value.get('actions'), list):
        raise ValueError('JSON gợi ý cần có trường actions là một danh sách.')
    if len(value['actions']) > 8:
        raise ValueError('JSON gợi ý chứa quá 8 hành động.')
    result = []
    for index, action in enumerate(value['actions'], 1):
        if not isinstance(action, dict) or not all(isinstance(action.get(key), str) for key in ('label', 'prompt')):
            raise ValueError(f'Gợi ý số {index} cần label và prompt là văn bản.')
        label, prompt = action['label'].strip(), action['prompt'].strip()
        if not 1 <= len(label) <= 80 or not 1 <= len(prompt) <= 4000:
            raise ValueError(f'Gợi ý số {index}: label cần 1–80 ký tự, prompt cần 1–4000 ký tự.')
        result.append(dict(id=uuid.uuid4().hex, label=label, prompt=prompt))
    return result


class RealtimeChat:
    def __init__(self, service):
        self.service = service
        self.store = RealtimeChatStore(service.store)
        self.store.recover()
        repaired = self.store.repair_actions(parse_actions)
        if repaired:
            log.info('Recovered %s saved realtime action responses', repaired)
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.active = None
        self.active_session = None
        self.preparing = False
        self.preparing_cid = None
        self.prepare_cancel = threading.Event()
        self.manual = deque()
        self.busy = dict.fromkeys(LANE_KINDS)
        self.retries = dict.fromkeys(LANE_KINDS)
        self.failures = {}
        self.runtime = {}
        self.ollama_summary_backlog_changed = False
        self.threads = [threading.Thread(target=self.work, args=(lane,), daemon=True, name='realtime-chat-'+lane) for lane in self.busy]
        for thread in self.threads:
            thread.start()

    def defaults(self):
        s = Settings.load()
        config = dict(selected_tab='', selected_tab_title='', summary_tab='', summary_tab_title='',
            actions_template='', summary_template='',
            prompt=s.chat_prompt, power=s.chat_chatgpt_power, summary_power=None, max_lines=0,
            attach_transcript=True, attach_history=False,
            screenshot=s.chat_screenshot, new_chat=False)
        config.update({k: v for k, v in defaults.get('realtime_chat').items()
                       if k in PREFERENCES and v is not None})
        return config

    def config(self, cid, preferences):
        saved, _ = self.store.settings(cid, self.defaults())
        # Old clients/archives may still contain these controls. They must not
        # reset context, drop transcript, or replace the internally managed tabs.
        config = {**saved, **{key: preferences[key] for key in PREFERENCES if preferences.get(key) is not None},
                'max_lines': 0, 'attach_transcript': True, 'attach_history': False, 'new_chat': False}
        if config.get('summary_power') is None:
            config['summary_power'] = config['power']
        self.normalize_prompts(config)
        return config

    @staticmethod
    def normalize_prompts(config):
        for lane in ('actions', 'summary'):
            if config.get(lane + '_prompt') is None:
                config[lane + '_prompt'] = defaults.get('realtime_chat', lane + '_prompt')
            if not config[lane + '_prompt'].strip():
                raise ValueError('Prompt Chat realtime không được để trống.')

    def state(self, cid):
        self.service.conversation(cid)
        config, _ = self.store.settings(cid, self.defaults())
        if config.get('summary_power') is None:
            config['summary_power'] = config['power']
        self.normalize_prompts(config)
        events = self.store.history(cid)
        suggestions = self.store.latest_actions(cid)
        settings = self.service.llm_settings(cid, 'realtime')
        with self.lock:
            return dict(config=config, running=self.active == cid, preparing=self.preparing,
                settings_locked=self.settings_locked(cid), chatgpt_allowed=settings.llm_allowed,
                provider_locked=self.provider_locked(), browser_allowed=settings.chatgpt_allowed,
                llm_provider=settings.llm_provider, llm_model=settings.llm_target()['model'],
                openrouter_model=settings.openrouter_model,
                attachments_allowed=settings.llm_attachments_allowed,
                free_plan=settings.llm_provider == 'chatgpt' and settings.chatgpt_plan == 'free',
                lanes={lane: {**self.runtime.get((cid, lane), {}), 'failures': self.lane_failures(cid, lane)}
                       for lane in self.busy},
                events=events, actions=suggestions)

    def lane_failures(self, cid, lane):
        in_progress = self.retries[lane] or self.busy[lane] or {}
        return [{**{key: error[key] for key in ('id', 'detail', 'error_code')}, 'kind': kind,
                 'retrying': in_progress.get('retry_id') == error['id']}
                for kind in LANE_KINDS[lane] if (error := self.failures.get((cid, kind)))]

    def settings_locked(self, cid):
        # Call with self.lock held so Start, Save and queue mutations are atomic.
        return self.preparing_cid == cid or self.active == cid or any(
            task and task['cid'] == cid for task in (*self.busy.values(), *self.retries.values(), *self.manual))

    def provider_locked(self):
        # Only one automatic realtime session may start at a time.
        return self.active is not None or self.preparing or any((*self.busy.values(), *self.retries.values(), *self.manual))

    def prepare_target(self, cid, target, *, setting_changed=False):
        # Caller holds self.lock. A setting alone does not start a new conversation's history.
        session = self.store.target_session(cid)
        if session and session['target'] == target:
            return session
        for lane, kinds in LANE_KINDS.items():
            for kind in kinds:
                if self.failures.pop((cid, kind), None):
                    self.runtime.pop((cid, lane), None)
        if session or (setting_changed and self.store.used_conversations(cid)):
            self.service.translations.sync_transcript(self.service.transcript_for(cid))
            lines = self.service.translations.lines(cid)
            anchor = {'origin': lines[-1]['origin'], 'offset': len(lines[-1]['source_text'])} if lines else {}
            context = transcript_tail(lines, anchor, MODEL_HANDOFF_CHARS)
            return self.store.set_target(cid, target, {'anchor': anchor, 'context': context})
        if not setting_changed:
            return self.store.set_target(cid, target)

    def stop_for_llm_change(self, previous, current, credentials_changed):
        with self.lock:
            conversations = {self.active, self.preparing_cid}
            conversations.update(task['cid'] for task in self.busy.values() if task)
            conversations.update(task['cid'] for task in self.retries.values() if task)
            conversations.update(task['cid'] for task in self.manual)
            conversations.discard(None)
            for cid in conversations:
                before = self.service.llm_settings(cid, 'realtime', previous).llm_target()
                after = self.service.llm_settings(cid, 'realtime', current).llm_target()
                if before != after or after['provider'] in credentials_changed:
                    self.stop(cid)
            if previous.llm_provider != current.llm_provider or any(
                getattr(previous, f'{provider}_model') != getattr(current, f'{provider}_model') for provider in API_PROVIDERS
            ):
                for cid in self.store.used_conversations():
                    before = self.service.llm_settings(cid, 'realtime', previous).llm_target()
                    after = self.service.llm_settings(cid, 'realtime', current).llm_target()
                    if before != after:
                        self.prepare_target(cid, after, setting_changed=True)

    def save(self, cid, config, *, remember=True):
        self.service.conversation(cid)
        with self.lock:
            if self.settings_locked(cid):
                raise BusyError('Bấm Stop và chờ yêu cầu đang xử lý dừng xong trước khi đổi cài đặt Chat realtime.')
            config = self.config(cid, config)
            preferences = {key: config[key] for key in PREFERENCES} if remember else None
            self.store.save(cid, config, new_conversation_defaults=preferences)
        return config

    def start(self, cid, config, return_tab=''):
        with self.lock:
            settings = self.service.llm_settings(cid, 'realtime')
            settings.require_llm()
            target = settings.llm_target()
            if self.provider_locked():
                raise BusyError('Một lượt Chat realtime đang chạy hoặc đang dừng. Nếu đang theo dõi cuộc hội thoại khác, hãy quay lại đó bấm Stop trước khi Start tại đây.')
            self.preparing = True
            self.preparing_cid = cid
            self.prepare_cancel.clear()
            failed_lanes = {lane for lane, kinds in LANE_KINDS.items()
                            if any((cid, kind) in self.failures for kind in kinds)}
        try:
            self.service.conversation(cid)
            old, _ = self.store.settings(cid, self.defaults())
            config = self.config(cid, config)
            reset = []
            preparation_errors = {}
            if target['provider'] == 'chatgpt':
                try:
                    tabs = {tab.key: tab for tab in chatgpt.list_chrome_chatgpt_tabs()}
                except Exception as exc:
                    tabs = {}
                    preparation_errors = dict.fromkeys(TAB_KEYS, exc)
                for lane, key in TAB_KEYS.items():
                    if self.prepare_cancel.is_set():
                        return self.state(cid)
                    if lane in preparation_errors:
                        continue
                    title = key + '_title'
                    duplicate = key == 'summary_tab' and config[key] == config['selected_tab']
                    if config[key] in tabs and not duplicate:
                        config[title] = tabs[config[key]].title
                    else:
                        try:
                            tab = chatgpt.open_new_chatgpt_tab(return_tab=return_tab)
                        except Exception as exc:
                            preparation_errors[lane] = exc
                            continue
                        config[key], config[title] = tab.key, tab.title
                        # Preserve a newly created tab if preparing the second one fails.
                        self.store.save(cid, config, [lane] if lane not in failed_lanes else [])
                    if old[key] != config[key] and lane not in failed_lanes:
                        reset.append(lane)
            with self.lock:
                self.store.save(cid, config, reset)
                if self.prepare_cancel.is_set():
                    return self.state(cid)
                self.active_session = self.prepare_target(cid, target)
                self.active = cid
                self.ollama_summary_backlog_changed = False
                for lane in self.busy:
                    self.runtime[cid, lane] = dict(status='waiting', detail='Đang chờ transcript mới', due=time.monotonic(),
                                                  fresh=False)
                for lane, exc in preparation_errors.items():
                    self.record_failure(lane, dict(cid=cid, kind=lane, config=config, session=self.active_session,
                                                   prepare_tab=True), exc)
            return self.state(cid)
        finally:
            with self.lock:
                self.preparing = False
                self.preparing_cid = None

    def stop(self, cid=None):
        """Stop one conversation, or all realtime work when capture is paused."""
        with self.lock:
            if cid is None or self.preparing_cid == cid:
                self.prepare_cancel.set()
            if cid is None or self.active == cid:
                self.active = None
                self.active_session = None
            for task in self.busy.values():
                if task and (cid is None or task['cid'] == cid):
                    task['cancel'].set()
            for lane, task in self.retries.items():
                if task and (cid is None or task['cid'] == cid):
                    self.retries[lane] = None
            for task in list(self.manual):
                if cid is None or task['cid'] == cid:
                    self.manual.remove(task)
                    self.store.update(task['id'], 'cancelled', detail='Đã dừng trước khi gửi.')

    def send(self, cid, message, files, action_id=''):
        settings = self.service.llm_settings(cid, 'realtime')
        settings.require_llm()
        target = settings.llm_target()
        self.service.conversation(cid)
        config, _ = self.store.settings(cid, self.defaults())
        if target['provider'] == 'chatgpt' and not config['selected_tab']:
            raise ValueError('Bấm Start lần đầu để app chuẩn bị hai tab ChatGPT trước khi gửi.')
        if action_id:
            action = next((item for item in self.state(cid)['actions'] if item['id'] == action_id), None)
            if not action:
                raise ValueError('Danh sách gợi ý đã đổi. Hãy chọn một gợi ý đang hiển thị.')
            message = action['prompt']
        if not message.strip():
            raise ValueError('Nhập câu hỏi trước khi gửi.')
        if files:
            settings.require_llm_attachments()
        for name in files:
            self.service.file_path(cid, name)
        with self.lock:
            settings = self.service.llm_settings(cid, 'realtime')
            settings.require_llm(target)
            if settings.llm_target() != target:
                raise BusyError('Model đã đổi. Hãy gửi lại câu hỏi.')
            if self.preparing or sum(task['cid'] != cid for task in self.manual) >= 20:
                raise BusyError('Đang chuẩn bị tab hoặc hàng đợi đã đầy.')
            if target['provider'] in API_PROVIDERS:
                self.store.save(cid, config)
            session = self.prepare_target(cid, target)
            eid = self.store.create(cid, 'chat', message.strip(), files)
            self.failures.pop((cid, 'chat'), None)
            retry = self.retries['actions']
            if retry and retry['cid'] == cid and retry['kind'] == 'chat':
                self.retries['actions'] = None
            # User requests supersede work on the shared suggestions/reply tab.
            detail = 'Đã hủy để ưu tiên câu hỏi mới của bạn.'
            for task in list(self.manual):
                if task['cid'] == cid:
                    self.store.update(task['id'], 'cancelled', detail=detail)
                    self.manual.remove(task)
            task = self.busy['actions']
            if task and task['cid'] == cid:
                task['cancel_detail'] = detail
                task['cancel'].set()
                self.status(cid, 'actions', detail='Đang dừng lượt hiện tại để trả lời câu hỏi của bạn…')
            self.manual.appendleft(dict(id=eid, cid=cid, kind='chat', message=message.strip(), files=files,
                                     config=config, session=session, cancel=threading.Event()))
        return {'id': eid}

    def retry(self, cid, kind, failure_id, return_tab=''):
        self.service.conversation(cid)
        lane = 'summary' if kind == 'summary' else 'actions'
        with self.lock:
            failure = self.failures.get((cid, kind))
            if not failure or failure['id'] != failure_id:
                raise BusyError('Lượt lỗi đã thay đổi. Hãy tải lại trạng thái trước khi thử lại.')
            busy = self.busy[lane] or {}
            if self.preparing or self.retries[lane] or busy.get('retry_id'):
                raise BusyError('Cột này đang xử lý một lượt thử lại.')
            task = failure['task']
            settings = self.service.llm_settings(cid, 'realtime')
            target = task['session']['target']
            settings.require_llm(target)
            if target != settings.llm_target():
                raise BusyError('Model đã đổi. Hãy bắt đầu một lượt mới.')
            config, _ = self.store.settings(cid, self.defaults())
            self.retries[lane] = dict(task, config=config, cancel=threading.Event(), retry_id=failure_id,
                                      return_tab=return_tab, cancel_detail='Đã dừng.')
        return {'ok': True}

    def record_failure(self, lane, task, exc, detail=None):
        detail = str(exc) if detail is None else detail
        error_code = getattr(exc, 'code', '')
        if isinstance(exc, (chatgpt.ChatGPTTabClosed, chatgpt.ChatGPTTabLimitReached)):
            task['prepare_tab'] = True
        cid, kind = task['cid'], task['kind']
        with self.lock:
            self.failures[cid, kind] = dict(id=uuid.uuid4().hex, task=task, detail=detail, error_code=error_code)
            self.status(cid, lane, status='error', kind=kind, detail=detail, partial='', error_code=error_code)

    def prepare_retry_tab(self, cid, lane, task):
        key = TAB_KEYS[lane]
        title = key + '_title'
        config = task['config']
        tabs = {tab.key: tab for tab in chatgpt.list_chrome_chatgpt_tabs()}
        current = tabs.get(config[key])
        if not current or config['selected_tab'] == config['summary_tab']:
            current = chatgpt.open_new_chatgpt_tab(return_tab=task.get('return_tab', ''))
        with self.lock:
            # The other worker may also be recovering its tab.
            saved, _ = self.store.settings(cid, self.defaults())
            saved.update({key: current.key, title: current.title})
            self.store.save(cid, saved)
        config.update({key: current.key, title: current.title})
        task['prepare_tab'] = False

    def transcript_added(self, cid):
        with self.lock:
            if cid and self.active == cid and self.active_session['target']['provider'] == 'ollama':
                self.ollama_summary_backlog_changed = True

    def ready_ollama_summary(self):
        with self.lock:
            if not self.active or not self.ollama_summary_backlog_changed:
                return None
            cid = self.active
            runtime = self.runtime[cid, 'summary']
            if (cid, 'summary') in self.failures or runtime['status'] == 'error' or runtime['due'] <= time.monotonic():
                return None
            handoff = self.active_session['handoff']
            self.ollama_summary_backlog_changed = False
        _, cursors = self.store.settings(cid, self.defaults(), provider='ollama')
        cursor = cursors['summary'] or (handoff['anchor'] if handoff else {})
        if self.service.translations.transcript_reaches(cid, cursor, llm.OLLAMA_TRANSCRIPT_CHARS):
            return runtime
        return None

    def work(self, lane):
        while not self.closed.wait(.2):
            ready = None
            if lane == 'summary':
                try:
                    ready = self.ready_ollama_summary()
                except Exception:
                    log.exception('Could not check Ollama summary backlog')
            with self.lock:
                if lane == 'actions' and self.manual:
                    task = self.manual.popleft()
                elif self.retries[lane]:
                    task = self.retries[lane]
                    self.retries[lane] = None
                elif self.active:
                    cid = self.active
                    runtime = self.runtime[cid, lane]
                    if (any((cid, kind) in self.failures for kind in LANE_KINDS[lane]) or runtime['status'] == 'error'
                            or (runtime is not ready and runtime['due'] > time.monotonic())):
                        continue
                    config, _ = self.store.settings(cid, self.defaults())
                    runtime['due'] = time.monotonic() + config['interval']
                    if lane == 'summary':
                        self.ollama_summary_backlog_changed = False
                    task = dict(cid=cid, kind=lane, config=config, session=self.active_session, cancel=threading.Event())
                else:
                    continue
                self.busy[lane] = task
            try:
                self.run(lane, task)
            except Exception:
                log.exception('Realtime chat worker failed')
            finally:
                with self.lock:
                    self.busy[lane] = None
                    if (task['kind'] == 'chat' or task.get('retry_id')) and self.active == task['cid']:
                        self.runtime[task['cid'], lane]['due'] = time.monotonic() + task['config']['interval']
                    if (lane == 'summary' and task.get('id') and task['session'] is self.active_session
                            and task['session']['target']['provider'] == 'ollama'):
                        # The cursor advanced and another full batch may already be waiting.
                        self.ollama_summary_backlog_changed = True

    def status(self, cid, lane, **values):
        with self.lock:
            self.runtime.setdefault((cid, lane), dict(due=0, fresh=False)).update(values)

    def run(self, lane, task):
        cid, config, cancel = task['cid'], task['config'], task['cancel']
        eid = task.get('id')
        cursor = None
        answer = ''
        response_source = {}
        try:
            if cancel.is_set():
                raise chatgpt.ChatGPTCancelled('Đã dừng.')
            settings = self.service.llm_settings(cid, 'realtime')
            session = task['session']
            target, revision, handoff = session['target'], session['revision'], session['handoff']
            settings.require_llm(target)
            if task.get('prepare_tab'):
                self.prepare_retry_tab(cid, lane, task)
            api_provider = target['provider'] in API_PROVIDERS
            provider_label = API_PROVIDERS.get(target['provider'], 'ChatGPT')
            if api_provider:
                response_source['llm'] = target
            transcript = self.service.transcript_for(cid)
            _, cursors = self.store.settings(cid, self.defaults(), provider=target['provider'])
            batch = task.get('batch')
            if batch is None:
                self.service.translations.sync_transcript(transcript)
                lines = self.service.translations.lines(cid)
                local = target['provider'] == 'ollama'
                anchor = handoff['anchor'] if handoff else {}
                previous = cursors[lane]
                delta, end = transcript_delta(lines, previous or anchor, max_chars=llm.OLLAMA_TRANSCRIPT_CHARS if local else 12000)
                prior = handoff['context'] if handoff and not previous else ''
                if api_provider and previous:
                    prior = transcript_tail(lines, previous, 4000 if local else 24000, after=anchor)
                batch = task['batch'] = dict(delta=delta, start=previous, end=end, prior=prior)
            delta, prior = batch['delta'], batch['prior']
            # A subsequent manual question may already have advanced this lane.
            # Replaying an earlier batch must never move its cursor backwards.
            if cursors[lane] in (batch['start'], batch['end']):
                cursor = batch['end']
            if task['kind'] != 'chat' and not delta:
                with self.lock:
                    self.failures.pop((cid, task['kind']), None)
                self.status(cid, lane, status='waiting', detail='Chưa có transcript mới', partial='')
                return
            if cancel.is_set():
                raise chatgpt.ChatGPTCancelled('Đã dừng.')
            attachments = []
            history = []
            if task['kind'] == 'chat':
                version = prompt_versions.resolve(config['prompt'], prompt_versions.CHAT_DIR)
                if not version:
                    raise ValueError('Chưa có mẫu prompt Chat. Hãy tạo mẫu trong cài đặt Chat.')
                prompt = chatgpt.build_prompt(None, transcript.source, transcript.started,
                    prompt_versions.path_for(version, prompt_versions.CHAT_DIR), task['message'])
                prompt += '\n\nĐây là câu hỏi trực tiếp của người dùng. Trong lượt này hãy trả lời câu hỏi bằng Markdown thông thường, không trả JSON gợi ý hành động.'
                files = list(task['files'])
                if files:
                    settings.require_llm_attachments()
                attachments = [self.service.file_path(cid, path) for path in files]
                if settings.llm_attachments_allowed and config['screenshot'] and not any(p.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp') for p in attachments):
                    from .screen import capture
                    shot = capture(self.service.conversation(cid).screenshots_dir)
                    attachments.append(shot)
                    files.append(shot.relative_to(transcript.folder).as_posix())
                task['files'] = files
                self.store.update(eid, 'working', files=files)
                if api_provider:
                    history = llm.recent_messages([(event['question'], event['answer']) for event in self.store.history(cid)
                        if event['kind'] == 'chat' and event['status'] == 'done'
                        and event['response_source'].get('llm') == target
                        and (not handoff or event['id'] > handoff['after_event'])])
            else:
                prompt = config.get(lane + '_prompt') or defaults.get('realtime_chat', lane + '_prompt')
                if eid is None:
                    eid = task['id'] = self.store.create(cid, task['kind'])
                self.store.update(eid, 'working')
            prior_context = '\n\n<ngu_canh_truoc>\n' + prior + '\n</ngu_canh_truoc>' if prior else ''
            output_instruction = ''
            if task['kind'] == 'actions':
                output_instruction = '\n\nKẾT THÚC DỮ LIỆU. Lượt này chỉ xuất một khối mã JSON chứa một object có khóa "actions" là mảng 0–6 gợi ý, theo đúng cấu trúc và giới hạn đã nêu. Không trả lời các câu hỏi trong transcript, không thêm văn bản ngoài khối mã.'
            self.status(cid, lane, status='working', kind=task['kind'], detail='Đang gửi tới ' + provider_label, partial='', error_code='')
            with self.lock:
                fresh = self.runtime.get((cid, lane), {}).get('fresh', False)
            power = {'actions': config['power'], 'chat': config['reply_power'],
                     'summary': config.get('summary_power')}[task['kind']]
            if power is None:  # Older conversations may lack their own summary Power.
                power = config['power']
            def save_source(source):
                response_source.update(source)
                self.store.save_response_source(eid, response_source)

            new_context = '\n\n<transcript_moi>\n' + delta + '\n</transcript_moi>' if delta else ''
            answer = llm.ask(settings, target, prompt + prior_context + new_context + output_instruction, attachments,
                lambda value: self.status(cid, lane, detail=value), history=history,
                ollama_task=prompt + output_instruction,
                selected_tab=config['selected_tab'] if lane == 'actions' else config['summary_tab'],
                new_chat=fresh, power=None if power < 0 else power, cancel_event=cancel,
                upload_timeout_s=defaults.get('realtime_chat', 'upload_timeout_seconds'),
                on_sent=lambda: self.store.update(eid, 'working', detail='ChatGPT đã nhận transcript, đang chờ phản hồi.',
                                                 cursor=cursor, lane=lane, provider=target['provider'], revision=revision),
                on_partial=lambda value: self.status(cid, lane, partial=value),
                on_response_tab=lambda title: response_source.update(response_tab_title=title),
                on_response_source=save_source)
            if cancel.is_set():
                raise chatgpt.ChatGPTCancelled('Đã dừng.')
            if not answer.strip():
                raise ValueError(f'{provider_label} trả câu trả lời trống.')
            # Receiving a response confirms that this tab has received the delta,
            # even if its suggestion JSON is malformed. Never resend it blindly.
            self.store.update(eid, 'received', answer, source=response_source, cursor=cursor, lane=lane,
                              provider=target['provider'], revision=revision)
            self.status(cid, lane, fresh=False)
            if task['kind'] == 'actions':
                answer = json.dumps(parse_actions(answer), ensure_ascii=False)
            self.store.update(eid, 'done', answer, source=response_source)
            with self.lock:
                self.failures.pop((cid, task['kind']), None)
            self.status(cid, lane, status='waiting', detail='Đã cập nhật', partial='')
        except BusyError:
            # The tab lock failed before sending. Retry later without consuming delta.
            with self.lock:
                if not cancel.is_set():
                    if task.get('retry_id'):
                        self.retries[lane] = task
                    elif task['kind'] == 'chat':
                        self.manual.appendleft(task)
            self.status(cid, lane, status='waiting', detail='Tab đang bận, chờ lượt tiếp theo', due=time.monotonic()+3)
            if eid:
                self.store.update(eid, 'queued' if task['kind'] == 'chat' and not cancel.is_set() else 'cancelled', detail='Tab đang bận')
            cancel.wait(1)
        except Exception as exc:
            status = 'cancelled' if cancel.is_set() else 'error'
            detail = task.get('cancel_detail', str(exc)) if cancel.is_set() else str(exc)
            if isinstance(exc, chatgpt.ChatGPTCopyError):
                response_source.update(exc.source)
            if not cancel.is_set() and isinstance(exc, chatgpt.ChatGPTTabLimitReached):
                detail += ' Đóng tab đã hết lượt rồi bấm Thử lại ở cột này.'
            if eid:
                self.store.update(eid, status, answer=answer, detail=detail, source=response_source)
            if cancel.is_set():
                self.status(cid, lane, status=status, detail=detail, partial='', error_code='')
            else:
                self.record_failure(lane, task, exc, detail)
            if isinstance(exc, chatgpt.ChatGPTLoginRequired):
                self.service.mark_chatgpt_signed_out()

    def close(self):
        self.closed.set()
        with self.lock:
            for task in self.busy.values():
                if task:
                    task['cancel'].set()
        for thread in self.threads:
            thread.join(timeout=2)
