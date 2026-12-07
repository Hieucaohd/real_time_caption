"""Public projections of saved conversation content for a single LAN share."""
import hashlib
import json
import mimetypes
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from caption.settings import Settings
from .lan_shares import is_lan_address
from .research_attachments import list_attachments, read_attachment
from .server_math import browser_markdown

Section = Literal['transcript', 'chat', 'research', 'summary', 'translation', 'vocab', 'realtime']
INLINE_IMAGES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/avif', 'image/bmp'}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
          "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
cached_markdown = lru_cache(maxsize=256)(browser_markdown)


def normalize_markdown(text):
    return cached_markdown(text) if len(text) <= 16_384 else browser_markdown(text)


def attachment_type(name):
    media = mimetypes.guess_type(name)[0]
    return media if media in INLINE_IMAGES else 'application/octet-stream'


def attachment_names(message):
    return list(dict.fromkeys(name for name in (*message.files, message.attachment) if name))


def file_links(service, cid, kind, key, names):
    files = []
    for position, path in enumerate(names):
        try:
            name = service.file_path(cid, path).name
        except (ValueError, OSError):
            continue
        files.append({'name': name, 'path': f'{kind}/{key}/{position}', 'type': attachment_type(name)})
    return files


def message_content(service, cid, kind):
    return [dict(id=m.id, role=m.role, time=m.created_at, author=m.header,
                 text=normalize_markdown(m.content) if m.role == 'bot' else m.content,
                 files=file_links(service, cid, 'message', m.id, attachment_names(m)))
            for m in service.store.messages(cid) if m.kind == kind and (kind != 'summary' or m.role == 'bot')]


def vocabulary(service, cid):
    words = {}
    fields = ('word', 'phonetic', 'part_of_speech', 'translation', 'meaning', 'sentence', 'context_translation')
    for message in service.store.messages(cid):
        if message.kind != 'vocab' or message.role != 'bot':
            continue
        try:
            items = json.loads(message.content)
        except ValueError:
            continue
        for item in items if isinstance(items, list) else ():
            if isinstance(item, dict) and isinstance(item.get('word'), str) and item['word'].strip():
                entry = {field: item.get(field) if isinstance(item.get(field), str) else '' for field in fields}
                key = tuple(entry[field].strip().casefold() for field in ('word', 'meaning', 'translation', 'sentence'))
                words[key] = entry
    return list(words.values())


def research(service, cid):
    nodes = []
    for node in service.research.store.list(cid):
        if node['hidden']:
            continue
        nid = node['id']
        files = []
        try:
            attachments = list_attachments(service, cid, nid, local_only=True)
        except KeyError:  # The host deleted this branch while the page was updating.
            continue
        for item in attachments:
            if item['available']:
                files.append({'name': item['name'], 'type': attachment_type(item['name']),
                              'path': f"node/{nid}/{item['position']}"})
        nodes.append(dict(id=nid, parent_id=node['parent_id'], title=node['title'], question=node['question'],
                          excerpt=node['excerpt'], text=normalize_markdown(node['answer']), files=files))
    return nodes


def translations(service, cid):
    with service.translations.connect() as db:
        lines = db.execute('''SELECT t.id, t.target_lang,
                COALESCE(NULLIF(t.batch_source,''),t.source_text) AS source, t.translated_text AS text
            FROM line_translations t JOIN translation_lines l ON l.id=t.line_id
            WHERE l.conversation_id=? AND t.status='done' AND t.id IN (
                SELECT MIN(a.id) FROM line_translations a JOIN translation_lines b ON b.id=a.line_id
                WHERE b.conversation_id=? AND a.status='done'
                GROUP BY a.fingerprint, COALESCE(NULLIF(a.batch_id,''), a.id)
            ) ORDER BY l.id,t.id''', (cid, cid))
        results = [dict(row, id='line-' + str(row['id'])) for row in lines]
        for row in db.execute('''SELECT id,source_text,translated_text FROM realtime_translations
                                 WHERE conversation_id=? ORDER BY id''', (cid,)):
            results.append(dict(id='realtime-' + str(row['id']), source=row['source_text'], text=row['translated_text']))
    return results


def realtime_events(service, cid):
    with service.store._connect() as db:
        rows = db.execute('''SELECT id,kind,question,answer,files,created_at,status FROM realtime_chat_events
            WHERE conversation_id=? AND (kind='chat' OR status='done') ORDER BY id''', (cid,)).fetchall()
    events = []
    for row in rows:
        if row['kind'] == 'actions':
            try:
                events.append(dict(id=row['id'], kind='actions', time=row['created_at'],
                    actions=[item['label'] for item in json.loads(row['answer']) if isinstance(item.get('label'), str)]))
            except (TypeError, ValueError, AttributeError):
                continue
        else:
            events.append(dict(id=row['id'], kind=row['kind'], time=row['created_at'], question=row['question'],
                text=normalize_markdown(row['answer']) if row['status'] == 'done' else '',
                files=file_links(service, cid, 'event', row['id'], json.loads(row['files']))))
    return events


def registered_attachment(service, cid, kind, key, position):
    if position < 0:
        raise KeyError(position)
    if kind == 'node':
        if service.research.store.get(cid, key)['hidden']:
            raise KeyError(key)
        return read_attachment(service, cid, key, position, local_only=True)
    if kind == 'message':
        message = next((m for m in service.store.messages(cid)
                        if str(m.id) == key and m.kind in ('chat', 'summary')), None)
        names = attachment_names(message) if message else []
    else:
        with service.store._connect() as db:
            row = db.execute("SELECT files FROM realtime_chat_events WHERE conversation_id=? AND id=? AND kind='chat'",
                             (cid, key)).fetchone()
        names = json.loads(row['files']) if row else []
    if position >= len(names):
        raise KeyError(position)
    path = service.file_path(cid, names[position])
    return path.name, path


def create_reader_app(shares):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    service = shares.service

    @app.middleware('http')
    async def reader_only(request, call_next):
        if not request.client or not is_lan_address(request.client.host):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers.update({'Cache-Control': 'no-store', 'Content-Security-Policy': POLICY,
            'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY'})
        return response

    def authorize(request, token):
        if len(token) == 43:
            cid = shares.resolve(token, request.url.hostname)
            if cid:
                return cid
        raise HTTPException(404)

    @app.get('/s/{token}')
    def reader(token: str, request: Request):
        try:
            authorize(request, token)
        except HTTPException:
            # Render the same public shell with a readable expiry message, but no content.
            return FileResponse(shares.assets / 'index.html', media_type='text/html', status_code=404)
        return FileResponse(shares.assets / 'index.html', media_type='text/html')

    @app.get('/s/{token}/content/{section}')
    def content(token: str, section: Section, request: Request):
        cid = authorize(request, token)
        try:
            conversation = service.conversation(cid)
            if section == 'transcript':
                data = service.transcript_for(cid).read_text()
            elif section in ('chat', 'summary'):
                data = message_content(service, cid, section)
            else:
                read = {'research': research, 'translation': translations, 'vocab': vocabulary, 'realtime': realtime_events}
                data = read[section](service, cid)
        except KeyError:
            raise HTTPException(404) from None
        authorize(request, token)
        settings = Settings.load()
        response = JSONResponse({'title': conversation.title, 'language': settings.web_language, 'data': data})
        etag = '"' + hashlib.sha256(response.body).hexdigest() + '"'
        if request.headers.get('if-none-match') == etag:
            return Response(status_code=304, headers={'ETag': etag})
        response.headers['ETag'] = etag
        return response

    @app.get('/s/{token}/files/{kind}/{key}/{position}')
    def file(token: str, kind: Literal['node', 'message', 'event'], key: str, position: int, request: Request):
        cid = authorize(request, token)
        try:
            name, content = registered_attachment(service, cid, kind, key, position)
        except (KeyError, ValueError, OSError):
            raise HTTPException(404) from None
        media = attachment_type(name)
        disposition = 'inline' if media in INLINE_IMAGES else 'attachment'
        authorize(request, token)
        if isinstance(content, Path):
            return FileResponse(content, media_type=media, filename=name, content_disposition_type=disposition)
        return Response(content, media_type=media,
                        headers={'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(name, safe='')}"})

    app.mount('/shared-assets', StaticFiles(directory=shares.assets / 'assets', check_dir=False), name='share-assets')
    return app
