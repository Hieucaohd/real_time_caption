"""Persistent conversations: SQLite is the index, folders hold the actual artifacts.

Each conversation owns a directory under ``transcripts/conversations``.  SQLite keeps
the searchable metadata and chat history; transcripts, summaries and screenshots stay
as ordinary files so they remain easy to inspect, back up and recover independently.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

from .paths import CONVERSATIONS_DB, CONVERSATIONS_DIR, TRANSCRIPTS_DIR
from .shared_access import BusyError, ProcessLock, capture_lock

log = logging.getLogger(__name__)
PART_LIMIT = 5 * 1024 * 1024
SNAPSHOT_DIR = Path(tempfile.gettempdir()) / "real_time_caption" / "context"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_name(value: str) -> str:
    value = re.sub(r"\s*\((default|read its text)\)", "", value, flags=re.I)
    value = re.sub(r"[^\w\-]+", "-", value, flags=re.UNICODE).strip("-")
    return value[:70].rstrip("-") or "conversation"


def _parse_time(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return datetime.now()


@dataclass(frozen=True)
class Conversation:
    id: str
    title: str
    source: str
    folder_name: str
    created_at: str
    updated_at: str
    last_started_at: str | None
    status: str
    voca_collection_id: str | None = None
    archived_at: str | None = None

    @property
    def folder(self) -> Path:
        return CONVERSATIONS_DIR / self.folder_name

    @property
    def screenshots_dir(self) -> Path:
        return self.folder / "screenshots"


@dataclass(frozen=True)
class ChatMessage:
    id: int
    conversation_id: str
    role: str
    kind: str
    header: str
    content: str
    attachment: str | None
    created_at: str
    files: tuple[str, ...] = ()
    response_tab_title: str = ''
    response_conversation_url: str = ''
    response_turn_id: str = ''
    response_message_id: str = ''
    response_position: int | None = None


class ConversationStore:
    def __init__(self, db_path: Path = CONVERSATIONS_DB):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        CONVERSATIONS_DIR.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA journal_mode = WAL")
            yield db
            db.commit()
        finally:
            db.close()

    def _init_schema(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    folder_name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_started_at TEXT,
                    status TEXT NOT NULL DEFAULT 'paused',
                    legacy_path TEXT UNIQUE,
                    voca_collection_id TEXT,
                    archived_at TEXT
                );
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'chat',
                    header TEXT NOT NULL,
                    content TEXT NOT NULL,
                    attachment TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_conversations_updated
                    ON conversations(updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_messages_conversation
                    ON chat_messages(conversation_id, id);
                CREATE TABLE IF NOT EXISTS chat_attachments (
                    message_id INTEGER NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL,
                    path TEXT NOT NULL,
                    PRIMARY KEY(message_id, position)
                );
                CREATE TABLE IF NOT EXISTS conversation_llm_tabs (
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    tab TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    PRIMARY KEY(conversation_id, tab)
                );
                CREATE TABLE IF NOT EXISTS web_preferences (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    theme TEXT NOT NULL CHECK (theme IN ('light', 'dark'))
                );
                CREATE TABLE IF NOT EXISTS livecaptions_preferences (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    microphone INTEGER CHECK (microphone IN (0, 1)),
                    language TEXT NOT NULL DEFAULT ''
                );
                """
            )
            db.execute('BEGIN IMMEDIATE')
            conversation_columns = {row['name'] for row in db.execute('PRAGMA table_info(conversations)')}
            if 'voca_collection_id' not in conversation_columns:
                db.execute('ALTER TABLE conversations ADD COLUMN voca_collection_id TEXT')
            if 'archived_at' not in conversation_columns:
                db.execute('ALTER TABLE conversations ADD COLUMN archived_at TEXT')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(chat_messages)')}
            for name in ('response_tab_title', 'response_conversation_url', 'response_turn_id', 'response_message_id'):
                if name not in columns:
                    db.execute(f"ALTER TABLE chat_messages ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
            if 'response_position' not in columns:
                db.execute('ALTER TABLE chat_messages ADD COLUMN response_position INTEGER CHECK(response_position >= 1)')
            # A previous process may have been killed while recording. Nothing is active
            # until this process explicitly starts a capture again.
            try:
                with capture_lock(self.db_path):
                    db.execute("UPDATE conversations SET status='paused' WHERE status='recording'")
            except BusyError:
                pass  # The other UI is still recording.

    @staticmethod
    def _row(row: sqlite3.Row | None) -> Conversation | None:
        if row is None:
            return None
        return Conversation(**{k: row[k] for k in Conversation.__dataclass_fields__})

    def list(self) -> list[Conversation]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM conversations ORDER BY updated_at DESC").fetchall()
        return [self._row(row) for row in rows if row is not None]  # type: ignore[misc]

    def web_theme(self) -> str:
        from . import defaults
        with self._connect() as db:
            row = db.execute('SELECT theme FROM web_preferences WHERE id=1').fetchone()
        return row['theme'] if row else defaults.get('web', 'theme')

    def livecaptions_preferences(self):
        from . import defaults
        with self._connect() as db:
            row = db.execute('SELECT microphone, language FROM livecaptions_preferences WHERE id=1').fetchone()
        return dict(microphone=bool(row['microphone']) if row['microphone'] is not None else None,
                    language=row['language']) if row else defaults.get('livecaptions')

    def save_livecaptions_preferences(self, preferences):
        with self._connect() as db:
            db.execute('''INSERT INTO livecaptions_preferences(id, microphone, language) VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET microphone=excluded.microphone, language=excluded.language''',
                (preferences['microphone'], preferences['language']))

    def save_web_theme(self, theme: str) -> None:
        if theme not in ('light', 'dark'):
            raise ValueError('Invalid web theme.')
        with self._connect() as db:
            db.execute('INSERT INTO web_preferences(id, theme) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET theme=excluded.theme', (theme,))

    def get(self, conversation_id: str) -> Conversation | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        return self._row(row)

    def set_archived(self, conversation_id: str, archived: bool) -> Conversation:
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = self._row(db.execute('SELECT * FROM conversations WHERE id=?', (conversation_id,)).fetchone())
            if current is None:
                raise KeyError('Conversation not found')
            if archived and current.status == 'recording':
                raise BusyError('Hãy tạm dừng thu transcript trước khi lưu trữ cuộc hội thoại.')
            archived_at = (current.archived_at or _now()) if archived else None
            if current.archived_at != archived_at:
                db.execute('UPDATE conversations SET archived_at=? WHERE id=?', (archived_at, conversation_id))
            return replace(current, archived_at=archived_at)

    def set_voca_collection(self, conversation_id: str, collection_id: str | None) -> None:
        with self._connect() as db:
            result = db.execute('UPDATE conversations SET voca_collection_id=? WHERE id=?',
                                (collection_id, conversation_id))
            if not result.rowcount:
                raise KeyError(conversation_id)

    def llm_tab_overrides(self, conversation_id: str) -> dict:
        with self._connect() as db:
            rows = db.execute('SELECT tab, provider, model FROM conversation_llm_tabs WHERE conversation_id=?',
                              (conversation_id,)).fetchall()
        return {row['tab']: {'provider': row['provider'], 'model': row['model']} for row in rows}

    def save_llm_tab(self, conversation_id: str, tab: str, override: dict | None) -> None:
        with self._connect() as db:
            if override is None:
                db.execute('DELETE FROM conversation_llm_tabs WHERE conversation_id=? AND tab=?', (conversation_id, tab))
            else:
                db.execute('''INSERT INTO conversation_llm_tabs(conversation_id, tab, provider, model) VALUES (?,?,?,?)
                    ON CONFLICT(conversation_id, tab) DO UPDATE SET provider=excluded.provider, model=excluded.model''',
                    (conversation_id, tab, override['provider'], override['model']))

    def create(self, source: str, title: str | None = None, created_at: datetime | None = None,
               *, initialize: Callable[[sqlite3.Connection, str], None] | None = None) -> Conversation:
        created = created_at or datetime.now()
        cid = uuid.uuid4().hex
        title = (title or source).strip() or "Conversation"
        folder_name = f"{_safe_name(title)}_{created:%Y-%m-%d_%H-%M-%S}_{cid[:8]}"
        folder = CONVERSATIONS_DIR / folder_name
        folder.mkdir(parents=True, exist_ok=False)
        (folder / "screenshots").mkdir()
        stamp = created.isoformat(timespec="seconds")
        with self._connect() as db:
            db.execute(
                "INSERT INTO conversations(id,title,source,folder_name,created_at,updated_at,status) "
                "VALUES(?,?,?,?,?,?, 'paused')",
                (cid, title, source, folder_name, stamp, stamp),
            )
            if initialize is not None:
                initialize(db, cid)
        self._write_manifest(cid)
        result = self.get(cid)
        assert result is not None
        return result

    def rename(self, conversation_id: str, title: str) -> Conversation:
        with capture_lock(self.db_path), ProcessLock(self.db_path.parent / 'cache' / 'chatgpt-request.lock'), ProcessLock(self.db_path.parent / 'cache' / 'web-job.lock'), ProcessLock(self.db_path.parent / 'cache' / 'research-prepare.lock'):
            return self._rename(conversation_id, title)

    def _rename(self, conversation_id: str, title: str) -> Conversation:
        current = self.get(conversation_id)
        if current is None:
            raise KeyError(conversation_id)
        title = " ".join(title.split()).strip()
        if not title:
            raise ValueError("Conversation name cannot be empty.")
        created = _parse_time(current.created_at)
        new_name = f"{_safe_name(title)}_{created:%Y-%m-%d_%H-%M-%S}_{current.id[:8]}"
        if new_name != current.folder_name:
            target = CONVERSATIONS_DIR / new_name
            if target.exists():
                raise FileExistsError(target)
            current.folder.rename(target)
        now = _now()
        with self._connect() as db:
            db.execute(
                "UPDATE conversations SET title=?, folder_name=?, updated_at=? WHERE id=?",
                (title, new_name, now, conversation_id),
            )
        self._write_manifest(conversation_id)
        result = self.get(conversation_id)
        assert result is not None
        return result

    def set_status(self, conversation_id: str, status: str) -> None:
        now = _now()
        last_started = now if status == "recording" else None
        with self._connect() as db:
            if last_started:
                db.execute(
                    "UPDATE conversations SET status=?, updated_at=?, last_started_at=? WHERE id=?",
                    (status, now, last_started, conversation_id),
                )
            else:
                db.execute(
                    "UPDATE conversations SET status=?, updated_at=? WHERE id=?",
                    (status, now, conversation_id),
                )
        self._write_manifest(conversation_id)

    def touch(self, conversation_id: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (_now(), conversation_id))

    def add_message(
        self,
        conversation_id: str,
        role: str,
        header: str,
        content: str,
        *,
        kind: str = "chat",
        attachment: Path | None = None,
        files: tuple[Path, ...] = (),
        response_tab_title: str = '',
        response_conversation_url: str = '',
        response_turn_id: str = '',
        response_message_id: str = '',
        response_position: int | None = None,
    ) -> int:
        created = _now()
        relative = None
        conversation = self.get(conversation_id)
        if attachment is not None and conversation is not None:
            try:
                relative = str(attachment.relative_to(conversation.folder))
            except ValueError:
                relative = str(attachment)
        file_paths = []
        for path in files:
            path = Path(path)
            try:
                file_paths.append(str(path.relative_to(conversation.folder)) if conversation else str(path))
            except ValueError:
                file_paths.append(str(path))
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO chat_messages(conversation_id,role,kind,header,content,attachment,created_at,response_tab_title,"
                "response_conversation_url,response_turn_id,response_message_id,response_position) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (conversation_id, role, kind, header, content, relative, created, response_tab_title,
                 response_conversation_url, response_turn_id, response_message_id, response_position),
            )
            db.executemany("INSERT INTO chat_attachments(message_id,position,path) VALUES(?,?,?)",
                           [(cursor.lastrowid, index, path) for index, path in enumerate(file_paths)])
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (created, conversation_id))
        self._write_chat_markdown(conversation_id)
        return int(cursor.lastrowid)

    def messages(self, conversation_id: str) -> list[ChatMessage]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM chat_messages WHERE conversation_id=? ORDER BY id", (conversation_id,)
            ).fetchall()
            attachments = db.execute(
                "SELECT a.* FROM chat_attachments a JOIN chat_messages m ON m.id=a.message_id "
                "WHERE m.conversation_id=? ORDER BY a.message_id,a.position", (conversation_id,)
            ).fetchall()
        files = {}
        for attachment in attachments:
            files.setdefault(attachment["message_id"], []).append(attachment["path"])
        return [ChatMessage(**dict(row), files=tuple(files.get(row["id"], ()))) for row in rows]

    def update_message_content(self, conversation_id: str, message_id: int, content: str) -> None:
        with self._connect() as db:
            db.execute('UPDATE chat_messages SET content=? WHERE conversation_id=? AND id=?',
                       (content, conversation_id, message_id))
        self._write_chat_markdown(conversation_id)

    def latest_summary(self, conversation_id: str) -> ChatMessage | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM chat_messages WHERE conversation_id=? AND kind='summary' "
                "AND role='bot' ORDER BY id DESC LIMIT 1",
                (conversation_id,),
            ).fetchone()
        return ChatMessage(**dict(row)) if row else None

    def summaries(self, conversation_id: str) -> list[ChatMessage]:
        """All saved ChatGPT summary answers for a conversation, oldest first."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM chat_messages WHERE conversation_id=? AND kind='summary' "
                "AND role='bot' ORDER BY id",
                (conversation_id,),
            ).fetchall()
        return [ChatMessage(**dict(row)) for row in rows]

    def chat_context_path(self, conversation_id: str) -> Path | None:
        messages = self.messages(conversation_id)
        if not messages:
            return None
        self._write_chat_markdown(conversation_id)
        conversation = self.get(conversation_id)
        return conversation.folder / "chat_history.md" if conversation else None

    def chat_context_snapshot(self, conversation_id: str) -> Path | None:
        """Return an immutable copy so adding the outgoing turn cannot change an upload in flight."""
        source = self.chat_context_path(conversation_id)
        if source is None:
            return None
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        target = SNAPSHOT_DIR / f"{conversation_id}_chat_{uuid.uuid4().hex}.md"
        shutil.copy2(source, target)
        return target

    def _write_chat_markdown(self, conversation_id: str) -> None:
        with ProcessLock(self.db_path.parent / 'cache' / 'chat-history.lock', timeout=5):
            self._write_chat_markdown_unlocked(conversation_id)

    def _write_chat_markdown_unlocked(self, conversation_id: str) -> None:
        conversation = self.get(conversation_id)
        if conversation is None:
            return
        lines = [f"# Chat history — {conversation.title}", ""]
        for message in self.messages(conversation_id):
            if message.kind == 'vocab':
                continue
            label = "You" if message.role == "user" else "ChatGPT"
            lines += [f"## {label} · {message.created_at}", "", message.content.strip(), ""]
            if message.files:
                lines += ["Attached files: " + ", ".join(Path(path).name for path in message.files), ""]
        (conversation.folder / "chat_history.md").write_text("\n".join(lines), encoding="utf-8")

    def _write_manifest(self, conversation_id: str) -> None:
        conversation = self.get(conversation_id)
        if conversation is None:
            return
        data = {
            "id": conversation.id,
            "title": conversation.title,
            "source": conversation.source,
            "created_at": conversation.created_at,
            "updated_at": conversation.updated_at,
            "last_started_at": conversation.last_started_at,
            "status": conversation.status,
        }
        conversation.folder.mkdir(parents=True, exist_ok=True)
        (conversation.folder / "conversation.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def import_legacy(self) -> int:
        """Non-destructively copy old top-level transcript files into conversations once."""
        imported = 0
        for old in sorted(TRANSCRIPTS_DIR.glob("*.txt")):
            try:
                with self._connect() as db:
                    exists = db.execute(
                        "SELECT 1 FROM conversations WHERE legacy_path=?", (str(old.resolve()),)
                    ).fetchone()
                if exists:
                    continue
                text = old.read_text(encoding="utf-8", errors="replace")
                source_match = re.search(r"^# Source:\s*(.+)$", text, re.M)
                started_match = re.search(r"^# Started:\s*(.+)$", text, re.M)
                source = source_match.group(1).strip() if source_match else old.stem.rsplit("_", 1)[0]
                try:
                    started = datetime.fromisoformat(started_match.group(1).strip()) if started_match else datetime.fromtimestamp(old.stat().st_mtime)
                except ValueError:
                    started = datetime.fromtimestamp(old.stat().st_mtime)
                conversation = self.create(source, source, started)
                shutil.copy2(old, conversation.folder / "transcript.txt")
                summary = old.with_name(old.stem + ".summary.md")
                if summary.exists():
                    shutil.copy2(summary, conversation.folder / "summaries.md")
                with self._connect() as db:
                    db.execute(
                        "UPDATE conversations SET legacy_path=?, updated_at=? WHERE id=?",
                        (str(old.resolve()), datetime.fromtimestamp(old.stat().st_mtime).isoformat(timespec="seconds"), conversation.id),
                    )
                self._write_manifest(conversation.id)
                imported += 1
            except OSError:
                log.exception("Could not import legacy transcript %s", old)
        return imported


class ConversationTranscript:
    """Append-only, optionally split transcript belonging to one conversation."""

    def __init__(self, conversation: Conversation, store: ConversationStore):
        self.conversation_id = conversation.id
        self.source = conversation.source
        self.started = _parse_time(conversation.created_at)
        self.folder = conversation.folder
        self.store = store
        self._line_open = False
        self._last_write_path: Path | None = None
        self._capture_text = ""
        self._capture_origin = ""
        self._capture_stamp = ""
        self._capture_lock = None

    @property
    def path(self) -> Path:
        """Compatibility path used by vocabulary lookup; a full merged snapshot if split."""
        parts = self.parts()
        if len(parts) <= 1:
            return parts[0] if parts else self.folder / "transcript.txt"
        return self.snapshot(0)

    @property
    def has_text(self) -> bool:
        return any(any(line.startswith("[") for line in p.read_text(encoding="utf-8", errors="ignore").splitlines()) for p in self.parts())

    def parts(self) -> list[Path]:
        first = self.folder / "transcript.txt"
        return ([first] if first.exists() else []) + sorted(self.folder.glob("transcript-[0-9][0-9][0-9][0-9].txt"))

    def begin_segment(self, source: str | None = None) -> None:
        if self._capture_lock is None:
            self._capture_lock = capture_lock(self.store.db_path).acquire()
        try:
            self._begin_segment(source)
        except Exception:
            self._capture_lock.release()
            self._capture_lock = None
            raise

    def _begin_segment(self, source: str | None = None) -> None:
        current = self.store.get(self.conversation_id)
        if current:
            self.folder = current.folder  # The other UI may have renamed it before capture.
        path = self._write_path()
        with open(path, "a", encoding="utf-8") as f:
            if path.stat().st_size == 0:
                f.write(f"# Source: {self.source}\n# Started: {self.started:%Y-%m-%d %H:%M:%S}\n")
            label = f" · Source: {source}" if source and source != self.source else ""
            f.write(f"\n# Continued: {datetime.now():%Y-%m-%d %H:%M:%S}{label}\n\n")
        self._line_open = False

    def _write_path(self, extra_bytes: int = 0) -> Path:
        parts = self.parts()
        path = parts[-1] if parts else self.folder / "transcript.txt"
        if path.exists() and path.stat().st_size + extra_bytes >= PART_LIMIT:
            path = self.folder / f"transcript-{len(parts) + 1:04d}.txt"
        return path

    def _flush_capture(self) -> list[tuple[str, str, str]]:
        if not self._capture_text.strip():
            return []
        result = [(self._capture_origin, self._capture_stamp, self._capture_text.strip())]
        self._capture_text = ""
        return result

    @property
    def pending_text(self) -> str:
        return self._capture_text.strip()

    def write(self, text: str, end_of_utterance: bool) -> list[tuple[str, str, str]]:
        extra = len(text.encode("utf-8")) + 32
        path = self._write_path(extra)
        new_part = not path.exists()
        completed = []
        with open(path, "a", encoding="utf-8") as f:
            if new_part:
                f.write(f"# Source: {self.source}\n# Continued transcript part\n\n")
            if new_part or not self._line_open:
                completed.extend(self._flush_capture())
                self._capture_origin = f"{path.name}:{f.tell()}"
                self._capture_stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                f.write(f"[{self._capture_stamp}] ")
            f.write(text + ("\n" if end_of_utterance else " "))
            f.flush()
        self._capture_text += text + " "
        self._last_write_path = path
        self._line_open = not end_of_utterance
        if end_of_utterance:
            completed.extend(self._flush_capture())
        return completed

    def read_text(self) -> str:
        return "\n".join(p.read_text(encoding="utf-8", errors="replace").rstrip() for p in self.parts()).strip()

    def snapshot(self, max_lines: int) -> Path:
        lines = self.read_text().splitlines()
        captions = [line for line in lines if line.startswith("[")]
        if max_lines > 0 and len(captions) > max_lines:
            headers = [line for line in lines if line.startswith("#")][:2]
            lines = headers + [f"# Excerpt: the last {max_lines} of {len(captions)} caption lines", ""] + captions[-max_lines:]
        elif len(self.parts()) == 1:
            return self.parts()[0]
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SNAPSHOT_DIR / f"{self.conversation_id}_transcript.txt"
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        return path

    def close(self) -> list[tuple[str, str, str]]:
        try:
            return self._close()
        finally:
            if self._capture_lock:
                try:
                    self.store.set_status(self.conversation_id, 'paused')
                finally:
                    self._capture_lock.release()
                    self._capture_lock = None

    def _close(self) -> list[tuple[str, str, str]]:
        if self._line_open:
            with open(self._last_write_path or self._write_path(), "a", encoding="utf-8") as f:
                f.write("\n")
            self._line_open = False
        return self._flush_capture()
