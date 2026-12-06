"""Transcript-line index and append-only translation attempts in the app SQLite DB."""

from __future__ import annotations

import re
import os
import sqlite3
import uuid
import threading
from contextlib import contextmanager
from datetime import datetime
from .shared_access import process_alive

_CAPTION = re.compile(r"^\[([^\]]+)\]\s*(.*)$")


def _google_passage_key(config, session_key):
    return 'google-sync:' + config.fingerprint + (':' + session_key if session_key else '')


class TranslationStore:
    UPSERT_LINE = (
        "INSERT INTO translation_lines(conversation_id,origin,stamp,source_text) VALUES(?,?,?,?) "
        "ON CONFLICT(conversation_id,origin) DO UPDATE SET source_text=excluded.source_text "
        "WHERE translation_lines.source_text<>excluded.source_text"
    )
    def __init__(self, db_path):
        self.db_path = db_path
        self._sync_lock = threading.Lock()
        self._synced_files = {}
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS translation_languages (
                    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                    source TEXT NOT NULL,
                    target TEXT NOT NULL CHECK (target <> source)
                );
                CREATE TABLE IF NOT EXISTS translation_language_defaults (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    source TEXT NOT NULL,
                    target TEXT NOT NULL CHECK (target <> source)
                );
                CREATE TABLE IF NOT EXISTS translation_lines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    origin TEXT NOT NULL, stamp TEXT NOT NULL, source_text TEXT NOT NULL,
                    UNIQUE(conversation_id, origin)
                );
                CREATE INDEX IF NOT EXISTS translation_lines_order ON translation_lines(conversation_id,id);
                CREATE TABLE IF NOT EXISTS line_translations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    line_id INTEGER NOT NULL REFERENCES translation_lines(id) ON DELETE CASCADE,
                    engine TEXT NOT NULL, model TEXT NOT NULL, source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    source_text TEXT NOT NULL, translated_text TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS translation_history ON line_translations(line_id,id);
                CREATE TABLE IF NOT EXISTS realtime_translations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    passage_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    source_text TEXT NOT NULL, translated_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(conversation_id, passage_key)
                );
                CREATE INDEX IF NOT EXISTS realtime_reading ON realtime_translations(conversation_id,fingerprint,id);
            """)
            # Existing databases keep all their single-line translation history.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(line_translations)")}
            for name, definition in (("batch_source", "TEXT NOT NULL DEFAULT ''"),
                                     ("batch_size", "INTEGER NOT NULL DEFAULT 1"),
                                     ("batch_id", "TEXT NOT NULL DEFAULT ''"),
                                     ("owner_pid", "INTEGER NOT NULL DEFAULT 0")):
                if name not in columns:
                    db.execute(f"ALTER TABLE line_translations ADD COLUMN {name} {definition}")
            realtime_columns = {row['name'] for row in db.execute('PRAGMA table_info(realtime_translations)')}
            if 'raw_text' not in realtime_columns:
                db.execute("ALTER TABLE realtime_translations ADD COLUMN raw_text TEXT NOT NULL DEFAULT ''")
            if 'source_anchor' not in realtime_columns:
                db.execute("ALTER TABLE realtime_translations ADD COLUMN source_anchor TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def language_pair(self, conversation_id):
        with self.connect() as db:
            row = db.execute('SELECT source, target FROM translation_languages WHERE conversation_id=?',
                             (conversation_id,)).fetchone()
        return (row['source'], row['target']) if row else None

    def seed_languages(self, db, conversation_id, fallback):
        row = db.execute('SELECT source, target FROM translation_language_defaults WHERE id=1').fetchone()
        pair = (row['source'], row['target']) if row else fallback
        db.execute('INSERT INTO translation_languages(conversation_id,source,target) VALUES (?,?,?)',
                   (conversation_id, *pair))

    def save_languages(self, conversation_id, source, target):
        with self.connect() as db:
            db.execute('''INSERT INTO translation_languages(conversation_id,source,target) VALUES (?,?,?)
                ON CONFLICT(conversation_id) DO UPDATE SET source=excluded.source, target=excluded.target''',
                (conversation_id, source, target))
            db.execute('''INSERT INTO translation_language_defaults(id,source,target) VALUES (1,?,?)
                ON CONFLICT(id) DO UPDATE SET source=excluded.source, target=excluded.target''',
                (source, target))

    def line(self, conversation_id, origin, stamp, text):
        with self.connect() as db:
            db.execute(self.UPSERT_LINE, (conversation_id, origin, stamp, text.strip()))
            return dict(db.execute("SELECT * FROM translation_lines WHERE conversation_id=? AND origin=?", (conversation_id, origin)).fetchone())

    def sync_transcript(self, transcript):
        # Stable byte offsets work across resume, rename and transcript splitting.
        # No file is changed and translations of identical repeated lines remain distinct.
        with self._sync_lock:
            parts = transcript.parts()
            signature = tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in parts)
            cid = transcript.conversation_id
            if self._synced_files.get(cid) == signature:
                return
            # File IO and parsing must not hold SQLite's single writer lock.
            records = []
            for path in parts:
                offset = 0
                with path.open("rb") as stream:
                    for raw in stream:
                        match = _CAPTION.match(raw.decode("utf-8", errors="replace").rstrip())
                        if match and match[2].strip():
                            records.append((cid, f"{path.name}:{offset}", match[1], match[2].strip()))
                        offset += len(raw)
            with self.connect() as db:
                existing = {row['origin']: row['source_text'] for row in db.execute(
                    'SELECT origin,source_text FROM translation_lines WHERE conversation_id=?', (cid,))}
            changed = [row for row in records if existing.get(row[1]) != row[3]]
            # Existing capture events already index most rows. Only missing or
            # revised rows need a write; release the lock between small batches.
            for start in range(0, len(changed), 128):
                with self.connect() as db:
                    db.executemany(self.UPSERT_LINE, changed[start:start+128])
            self._synced_files[cid] = signature
            if len(self._synced_files) > 128:
                del self._synced_files[next(iter(self._synced_files))]

    def lines(self, conversation_id, config=None):
        match = " AND t.fingerprint=? AND t.source_text=l.source_text" if config else ""
        args = (config.fingerprint, conversation_id) if config else (conversation_id,)
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT l.*, (SELECT engine||': '||status FROM line_translations t WHERE t.line_id=l.id"
                f"{match} ORDER BY t.id DESC LIMIT 1) AS last_state "
                "FROM translation_lines l WHERE conversation_id=? ORDER BY l.id", args)]

    def transcript_reaches(self, conversation_id, cursor, chars):
        """Check the unread character count, including separators between nonempty lines."""
        origin = cursor.get('origin', '')
        with self.connect() as db:
            row = db.execute('''
                SELECT COALESCE(SUM(size + 1), 0) - 1 >= ?
                FROM (
                    SELECT length(source_text) - CASE WHEN origin=? THEN ? ELSE 0 END AS size
                    FROM translation_lines
                    WHERE conversation_id=? AND id >= COALESCE((
                        SELECT id FROM translation_lines WHERE conversation_id=? AND origin=?
                    ), 0)
                    ORDER BY id LIMIT ?
                ) WHERE size > 0
            ''', (chars, origin, cursor.get('offset', 0), conversation_id, conversation_id, origin, chars + 1)).fetchone()
        return bool(row[0])

    def get_line(self, line_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM translation_lines WHERE id=?", (line_id,)).fetchone()
            return dict(row) if row else None

    def translation_context(self, conversation_id, config, before=None, limit=2):
        """Return recent finalized source/translation pairs for this conversation and language pair."""
        with self.connect() as db:
            rows = db.execute('''SELECT l.source_text,t.translated_text FROM translation_lines l
                JOIN line_translations t ON t.id=(SELECT id FROM line_translations
                    WHERE line_id=l.id AND fingerprint=? AND status='done' AND source_text=l.source_text
                    ORDER BY id DESC LIMIT 1)
                WHERE l.conversation_id=? AND l.id < COALESCE(?,9223372036854775807)
                ORDER BY l.id DESC LIMIT ?''', (config.fingerprint, conversation_id, before, limit)).fetchall()
        return [tuple(row) for row in reversed(rows)]

    def save_realtime(self, conversation_id, passage_key, config, source, text):
        with self.connect() as db:
            db.execute('''INSERT INTO realtime_translations
                (conversation_id,passage_key,fingerprint,source_text,translated_text,created_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(conversation_id,passage_key) DO UPDATE SET
                source_text=excluded.source_text, translated_text=excluded.translated_text''',
                (conversation_id, passage_key, config.fingerprint, source, text, datetime.now().isoformat()))

    def google_source(self, conversation_id, config, session_key=''):
        with self.connect() as db:
            row = db.execute('SELECT source_text FROM realtime_translations WHERE conversation_id=? AND passage_key=?',
                (conversation_id, _google_passage_key(config, session_key))).fetchone()
            return row['source_text'] if row else ''

    def append_google(self, conversation_id, config, source, raw, session_key='', source_anchor=''):
        """Mirror the current session; earlier sessions remain separate rows."""
        key = _google_passage_key(config, session_key)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            displayed = raw
            db.execute('''INSERT INTO realtime_translations
                (conversation_id,passage_key,fingerprint,source_text,translated_text,raw_text,created_at,source_anchor)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(conversation_id,passage_key) DO UPDATE SET
                source_text=excluded.source_text,translated_text=excluded.translated_text,raw_text=excluded.raw_text''',
                (conversation_id,key,config.fingerprint,source,displayed,raw,datetime.now().isoformat(),source_anchor))
            return displayed

    def popup_translation(self, conversation_id, config, session_key, source_anchor):
        """Read only the recent output of the active caption session."""
        with self.connect() as db:
            if config.engine == 'google_web':
                row = db.execute('''SELECT substr(translated_text,-1600) FROM realtime_translations
                    WHERE conversation_id=? AND passage_key=?''',
                    (conversation_id, _google_passage_key(config, session_key))).fetchone()
            else:
                row = db.execute('''SELECT substr(t.translated_text,-1600)
                    FROM translation_lines l JOIN line_translations t ON t.line_id=l.id
                    WHERE l.conversation_id=? AND l.id > COALESCE((
                        SELECT id FROM translation_lines WHERE conversation_id=? AND origin=?),0)
                    AND t.fingerprint=? AND t.status='done' AND t.source_text=l.source_text
                    ORDER BY l.id DESC,t.id DESC LIMIT 1''',
                    (conversation_id, conversation_id, source_anchor, config.fingerprint)).fetchone()
        return row[0] if row else ''

    def reading(self, conversation_id, config, lines=None):
        """Latest successful text in source order, without repeating batch answers."""
        if config.engine == 'google_web':
            lines = self.lines(conversation_id) if lines is None else lines
            with self.connect() as db:
                rows = db.execute('SELECT * FROM realtime_translations WHERE conversation_id=? AND fingerprint=? AND passage_key LIKE ? ORDER BY id',
                    (conversation_id, config.fingerprint, 'google-sync:' + config.fingerprint + '%')).fetchall()
            if rows:
                # The result belongs to the entire paragraph, never to arbitrary
                # individual sentences. Only highlight fully synchronized lines.
                segments, covered = [], set()
                anchors = {line['origin']: i + 1 for i, line in enumerate(lines)}
                normalized = [' '.join(line['source_text'].split()) for line in lines]
                for row in rows:
                    start = anchors.get(row['source_anchor'], len(lines)) if row['source_anchor'] else 0
                    ids, position = [], 0
                    source = ' '.join(row['source_text'].split())
                    for index in range(start, len(lines)):
                        text = normalized[index]
                        end = position + len(text)
                        if not source.startswith(text, position) or (end < len(source) and source[end] != ' '):
                            break
                        ids.append(lines[index]['id'])
                        position = end + 1
                    covered.update(ids)
                    segments.append({'line_id': 'google-sync:' + str(row['id']), 'line_ids': ids, 'text': row['translated_text']})
                return {'segments': segments, 'realtime': [], 'translated_lines': len(covered), 'total_lines': len(lines),
                        'synced_source': ' '.join(row['source_text'] for row in rows), 'paragraph_sync': True}
        with self.connect() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT t.* FROM line_translations t JOIN translation_lines l ON l.id=t.line_id "
                "WHERE l.conversation_id=? AND t.fingerprint=? ORDER BY t.id",
                (conversation_id, config.fingerprint))]
            sources = {row['id']: row['source_text'] for row in db.execute(
                'SELECT id, source_text FROM translation_lines WHERE conversation_id=? ORDER BY id', (conversation_id,))}
            realtime = [dict(row) for row in db.execute(
                'SELECT id, source_text, translated_text AS text FROM realtime_translations '
                'WHERE conversation_id=? AND fingerprint=? ORDER BY id', (conversation_id, config.fingerprint))]
        latest, legacy_counts, group_members = {}, {}, {}
        for row in rows:
            group = row['batch_id'] or str(row['id'])
            if not row['batch_id'] and row['batch_size'] > 1:
                # Old versions stored one attempt per member, with identical
                # batch metadata. Count complete groups so repeated utterances
                # with the same text and timestamp remain separate passages.
                signature = (row['created_at'], row['batch_source'], row['batch_size'])
                count = legacy_counts.get(signature, 0)
                legacy_counts[signature] = count + 1
                group = ('legacy', signature, count // row['batch_size'])
            if row['status'] == 'done' and row['source_text'] == sources.get(row['line_id']):
                group_members.setdefault(group, []).append(row['line_id'])
                latest[row['line_id']] = (group, row['translated_text'])
        segments, seen = [], set()
        for line_id in sources:
            if line_id not in latest:
                continue
            group, text = latest[line_id]
            if group not in seen:
                seen.add(group)
                segments.append({'line_id': line_id, 'line_ids': group_members[group], 'text': text})
        return {'segments': segments, 'realtime': realtime, 'translated_lines': len(latest), 'total_lines': len(sources)}

    def missing(self, conversation_id, config):
        if config.engine == 'google_web':
            lines = self.lines(conversation_id)
            return [] if '\n'.join(line['source_text'] for line in lines) == self.google_source(conversation_id, config) else lines
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT l.* FROM translation_lines l WHERE conversation_id=? AND NOT EXISTS ("
                "SELECT 1 FROM line_translations t WHERE t.line_id=l.id AND t.fingerprint=? "
                "AND t.source_text=l.source_text AND t.status='done') ORDER BY l.id",
                (conversation_id, config.fingerprint))]

    def history(self, line_id):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM line_translations WHERE line_id=? ORDER BY id", (line_id,))]

    def has_success(self, line, config):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM line_translations WHERE line_id=? AND fingerprint=? AND source_text=? AND status='done' LIMIT 1",
                              (line["id"], config.fingerprint, line["source_text"])).fetchone() is not None

    def begin(self, line, config):
        return self.begin_batch([line], config)[0]

    def begin_batch(self, lines, config):
        # Each source line links to the shared result and its full source context.
        # Never claim that an arbitrary paragraph is a per-sentence alignment.
        source = "\n".join(line["source_text"] for line in lines) if len(lines) > 1 else ""
        attempts = []
        batch_id = uuid.uuid4().hex
        with self.connect() as db:
            for line in lines:
                cursor = db.execute("INSERT INTO line_translations(line_id,engine,model,source_lang,target_lang,fingerprint,source_text,status,created_at,batch_source,batch_size) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                    (line["id"], config.engine, config.model, config.source, config.target,
                                     config.fingerprint, line["source_text"], "queued", datetime.now().isoformat(timespec="seconds"), source, len(lines)))
                attempts.append(cursor.lastrowid)
                db.execute('UPDATE line_translations SET owner_pid=?,batch_id=? WHERE id=?', (os.getpid(), batch_id, cursor.lastrowid))
        return attempts

    def finish(self, attempt, status, text="", error=""):
        with self.connect() as db:
            db.execute("UPDATE line_translations SET status=?,translated_text=?,error=? WHERE id=?", (status, text, error, attempt))

    def recover(self):
        with self.connect() as db:
            owners = db.execute("SELECT DISTINCT owner_pid FROM line_translations WHERE status IN ('queued','working')").fetchall()
            for owner in owners:
                if not process_alive(owner['owner_pid']):
                    db.execute("UPDATE line_translations SET status='cancelled',error='App closed before completion; retry manually.' WHERE status IN ('queued','working') AND owner_pid=?", (owner['owner_pid'],))
