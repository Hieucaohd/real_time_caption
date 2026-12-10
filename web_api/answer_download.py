import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from fastapi.responses import Response


ANSWER_FORMATS = ('md', 'docx', 'pdf')


def answer_download(content, format, worker, *, title='answer', rendered=False):
    if format not in ANSWER_FORMATS:
        raise ValueError('Choose Markdown, Word or PDF.')

    stem = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', '_', title).strip(' .')
    stem = stem.encode('utf-8')[:180].decode('utf-8', errors='ignore').rstrip(' .') or 'answer'
    if re.fullmatch(r'(?i)(?:CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³])', stem.split('.', 1)[0].rstrip()):
        stem = '_' + stem
    filename = f'{stem}.{format}'
    disposition = (f'attachment; filename="{filename}"' if filename.isascii()
                   else "attachment; filename*=UTF-8''" + quote(filename, safe=''))
    headers = {'Content-Disposition': disposition}
    if format == 'md':
        return Response(content, media_type='text/markdown', headers=headers)

    data = worker.submit(_render_document, content, format, rendered).result()
    return Response(data, media_type='application/octet-stream', headers=headers)


def _render_document(content, format, rendered):
    from caption.answer_export import export_html, prepare_html
    with TemporaryDirectory() as folder:
        destination = Path(folder) / f'answer.{format}'
        export_html(prepare_html(content, rendered=rendered), destination)
        return destination.read_bytes()
