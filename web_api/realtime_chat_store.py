"""Conversation-scoped realtime chat state and history in the shared SQLite DB."""
import json
import uuid
from datetime import datetime
from caption.defaults import realtime_scroll_preferences
from caption.settings import API_PROVIDERS


class RealtimeChatStore:
    def __init__(self, conversations):
        self.conversations = conversations
        with conversations._connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS realtime_prompt_templates (
                    kind TEXT NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL,
                    PRIMARY KEY(kind, name)
                );
                CREATE TABLE IF NOT EXISTS realtime_chat_settings (
                    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                    config TEXT NOT NULL,
                    actions_cursor TEXT NOT NULL DEFAULT '{}',
                    summary_cursor TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS realtime_chat_preferences (
                    id INTEGER PRIMARY KEY CHECK (id=1), config TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS realtime_chat_targets (
                    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                    revision TEXT NOT NULL, target TEXT NOT NULL, handoff TEXT
                );
                CREATE TABLE IF NOT EXISTS realtime_chat_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL, question TEXT NOT NULL DEFAULT '',
                    answer TEXT NOT NULL DEFAULT '', status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '', files TEXT NOT NULL DEFAULT '[]',
                    response_source TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS realtime_chat_history ON realtime_chat_events(conversation_id,id);
            ''')

    def recover(self):
        with self.conversations._connect() as db:
            db.execute("UPDATE realtime_chat_events SET status='interrupted',detail='Ứng dụng đã đóng trước khi nhận xong câu trả lời.' WHERE status IN ('queued','working','received')")

    def settings(self, cid, defaults, *, provider='chatgpt'):
        with self.conversations._connect() as db:
            row = db.execute('SELECT * FROM realtime_chat_settings WHERE conversation_id=?', (cid,)).fetchone()
        cursors = {'actions': {}, 'summary': {}}
        if not row:
            return defaults, cursors
        for lane in cursors:
            saved = json.loads(row[lane + '_cursor'])
            if provider in API_PROVIDERS:
                cursors[lane] = saved.get(provider, {})
            else:
                cursors[lane] = {key: value for key, value in saved.items() if key not in API_PROVIDERS}
        return {**defaults, **realtime_scroll_preferences(json.loads(row['config']))}, cursors

    def target_session(self, cid):
        with self.conversations._connect() as db:
            row = db.execute('SELECT revision,target,handoff FROM realtime_chat_targets WHERE conversation_id=?', (cid,)).fetchone()
        if row:
            return {'revision': row['revision'], 'target': json.loads(row['target']),
                    'handoff': json.loads(row['handoff']) if row['handoff'] else None}

    def used_conversations(self, cid=None):
        with self.conversations._connect() as db:
            return [row[0] for row in db.execute('''SELECT s.conversation_id FROM realtime_chat_settings s
                LEFT JOIN realtime_chat_targets t ON t.conversation_id=s.conversation_id
                WHERE (? IS NULL OR s.conversation_id=?) AND
                    (t.conversation_id IS NOT NULL OR s.actions_cursor<>'{}' OR s.summary_cursor<>'{}')''', (cid, cid))]

    def set_target(self, cid, target, handoff=None):
        revision = uuid.uuid4().hex
        with self.conversations._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if handoff is not None:
                last_event = db.execute('SELECT COALESCE(MAX(id), 0) FROM realtime_chat_events WHERE conversation_id=?', (cid,)).fetchone()[0]
                handoff = {**handoff, 'after_event': last_event}
                db.execute("UPDATE realtime_chat_settings SET actions_cursor='{}', summary_cursor='{}' WHERE conversation_id=?", (cid,))
            db.execute('''INSERT INTO realtime_chat_targets(conversation_id,revision,target,handoff) VALUES(?,?,?,?)
                ON CONFLICT(conversation_id) DO UPDATE SET revision=excluded.revision,target=excluded.target,handoff=excluded.handoff''',
                (cid, revision, json.dumps(target), json.dumps(handoff, ensure_ascii=False) if handoff is not None else None))
        return {'revision': revision, 'target': target, 'handoff': handoff}

    def tab_keys(self):
        """Reserve both lanes across conversations, including stopped/saved sessions."""
        with self.conversations._connect() as db:
            rows = db.execute('SELECT config FROM realtime_chat_settings').fetchall()
        keys = set()
        for row in rows:
            config = json.loads(row['config'])
            for field in ('selected_tab', 'summary_tab'):
                key = config.get(field)
                if isinstance(key, str) and key:
                    keys.add(key)
        return keys

    def repair_actions(self, parse):
        """Recover saved copy-format failures locally; never consume a cursor or send."""
        last, repaired = 0, 0
        while True:
            with self.conversations._connect() as db:
                rows = db.execute("SELECT id,answer FROM realtime_chat_events WHERE kind='actions' AND status='error' AND answer<>'' AND id>? ORDER BY id LIMIT 100", (last,)).fetchall()
            if not rows:
                return repaired
            for row in rows:
                last = row['id']
                try:
                    answer = json.dumps(parse(row['answer']), ensure_ascii=False)
                except ValueError:
                    continue
                with self.conversations._connect() as db:
                    repaired += db.execute("UPDATE realtime_chat_events SET answer=?,status='done',detail='Đã khôi phục gợi ý từ phản hồi đã lưu.' WHERE id=? AND status='error' AND answer=?",
                                           (answer, row['id'], row['answer'])).rowcount

    @staticmethod
    def seed_settings(db, cid):
        db.execute('''INSERT INTO realtime_chat_settings(conversation_id, config)
            SELECT ?, config FROM realtime_chat_preferences WHERE id=1''', (cid,))

    def save(self, cid, config, reset=(), *, new_conversation_defaults=None):
        with self.conversations._connect() as db:
            db.execute('INSERT INTO realtime_chat_settings(conversation_id,config) VALUES(?,?) ON CONFLICT(conversation_id) DO UPDATE SET config=excluded.config',
                (cid, json.dumps(config, ensure_ascii=False)))
            for lane in reset:
                assert lane in ('actions', 'summary')
                db.execute(f"UPDATE realtime_chat_settings SET {lane}_cursor=json_remove({lane}_cursor,'$.origin','$.offset') WHERE conversation_id=?", (cid,))
            if new_conversation_defaults is not None:
                db.execute('''INSERT INTO realtime_chat_preferences(id, config) VALUES (1, ?)
                    ON CONFLICT(id) DO UPDATE SET config=excluded.config''',
                    (json.dumps(new_conversation_defaults, ensure_ascii=False),))

    def create(self, cid, kind, question='', files=()):
        with self.conversations._connect() as db:
            return db.execute('INSERT INTO realtime_chat_events(conversation_id,kind,question,status,files,created_at) VALUES(?,?,?,?,?,?)',
                (cid, kind, question, 'queued', json.dumps(list(files)), datetime.now().isoformat(timespec='seconds'))).lastrowid

    def update(self, eid, status, answer='', detail='', source=None, files=None, cursor=None, lane=None, provider='chatgpt', revision=None):
        with self.conversations._connect() as db:
            db.execute('UPDATE realtime_chat_events SET status=?,answer=?,detail=?,response_source=? WHERE id=?',
                (status, answer, detail, json.dumps(source or {}), eid))
            if files is not None:
                db.execute('UPDATE realtime_chat_events SET files=? WHERE id=?', (json.dumps(files), eid))
            if cursor is not None:
                assert lane in ('actions', 'summary')
                column = lane + '_cursor'
                if provider in API_PROVIDERS:
                    updated = f'json_set({column}, ?, json(?))'
                    parameters = (f'$.{provider}', json.dumps(cursor))
                else:
                    updated = f"json_patch(json_remove({column},'$.origin','$.offset'),json(?))"
                    parameters = (json.dumps(cursor),)
                db.execute(f'''UPDATE realtime_chat_settings SET {column}={updated}
                    WHERE conversation_id=(SELECT conversation_id FROM realtime_chat_events WHERE id=?)
                    AND (? IS NULL OR ?=(SELECT revision FROM realtime_chat_targets
                        WHERE conversation_id=realtime_chat_settings.conversation_id))''', (*parameters, eid, revision, revision))

    def save_response_source(self, eid, source):
        with self.conversations._connect() as db:
            db.execute('UPDATE realtime_chat_events SET response_source=? WHERE id=?', (json.dumps(source), eid))

    def latest_actions(self, cid):
        with self.conversations._connect() as db:
            row = db.execute("SELECT answer FROM realtime_chat_events WHERE conversation_id=? AND kind='actions' AND status='done' ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        return json.loads(row['answer']) if row else []

    def recent_activity(self, cid):
        with self.conversations._connect() as db:
            rows = db.execute('''SELECT id, kind, status, detail, created_at FROM realtime_chat_events
                                 WHERE conversation_id=? ORDER BY id DESC LIMIT 30''', (cid,)).fetchall()
        return [dict(id=f'realtime-{row["id"]}', kind=f'realtime-{row["kind"]}', status=row['status'],
                     detail=row['detail'], created_at=row['created_at']) for row in reversed(rows)]

    def history(self, cid, before=None):
        with self.conversations._connect() as db:
            rows = db.execute('SELECT * FROM realtime_chat_events WHERE conversation_id=? AND id<? ORDER BY id DESC LIMIT 200',
                              (cid, before if before is not None else 2**63-1)).fetchall()
        result = []
        for row in reversed(rows):
            value = dict(row)
            value['files'] = json.loads(value['files'])
            value['response_source'] = json.loads(value['response_source'])
            result.append(value)
        return result


def cursor_position(lines, cursor):
    if not cursor:
        return 0, 0
    for i, row in enumerate(lines):
        if row['origin'] == cursor.get('origin'):
            return i, int(cursor.get('offset', 0))
    raise ValueError('Không tìm thấy mốc transcript đã gửi. Hãy chọn tab ChatGPT mới để bắt đầu lại.')


def transcript_delta(lines, cursor, initial_limit=0, max_chars=12000):
    """Cap each batch without dropping backlog."""
    start, offset = 0, 0
    if cursor:
        start, offset = cursor_position(lines, cursor)
    elif initial_limit:
        start = max(0, len(lines) - initial_limit)
    parts, size, end = [], 0, dict(cursor)
    for row in lines[start:]:
        text = row['source_text']
        tail = text[offset:]
        if tail:
            room = max_chars - size - (1 if parts else 0)
            if room <= 0:
                break
            piece = tail[:room]
            parts.append(piece)
            size += len(piece) + (1 if len(parts) > 1 else 0)
            end = {'origin': row['origin'], 'offset': offset + len(piece)}
            if len(piece) < len(tail):
                break
        offset = 0
    return '\n'.join(parts), end


def transcript_tail(lines, cursor, max_chars, after=None):
    """Read a bounded suffix ending at cursor, optionally excluding text before after."""
    if not cursor:
        return ''
    end, offset = cursor_position(lines, cursor)
    start, start_offset = cursor_position(lines, after)
    parts, remaining = [], max_chars
    for i in range(end, start - 1, -1):
        text = lines[i]['source_text'][start_offset if i == start else 0:offset if i == end else None]
        if not text:
            continue
        remaining -= bool(parts)
        if remaining <= 0:
            break
        parts.append(text[-remaining:])
        remaining -= len(parts[-1])
        if remaining <= 0:
            break
    return '\n'.join(reversed(parts))
