from typing import Annotated, Literal
import mimetypes
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from caption.settings import OLLAMA_MODEL_PATTERN, Settings
from .answer_download import answer_download
from .server_math import browser_markdown
from .response_source import ResponseSourceInput

router = APIRouter(prefix='/api/conversations/{cid}/research')
preferences_router = APIRouter(prefix='/api/research')
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


class RootInput(BaseModel):
    message_id: int


class BranchConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    selected_tab: str | None = Field(default=None, max_length=500)
    power: int | None = Field(default=None, ge=-1, le=2)
    attach_transcript: bool | None = None
    max_lines: int | None = Field(default=None, ge=0, le=1_000_000)
    screenshot: bool | None = None
    prompt: str | None = Field(default=None, max_length=500)
    attach_history: bool | None = None
    ancestor_depth: int | None = Field(default=None, ge=-1, le=10000, strict=True)
    new_chat: bool | None = None
    tab_mode: Literal['existing', 'new', 'branch'] | None = None
    batch_questions: bool | None = None


class StoredOpenRouterTarget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: Literal['openrouter']
    model: str = Field(min_length=3, max_length=200, pattern=r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_./:+-]+$')


class StoredCloudflareTarget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: Literal['cloudflare']
    model: str = Field(max_length=200, pattern=r'^@cf/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')


class StoredGroqTarget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: Literal['groq']
    model: str = Field(max_length=200, pattern=r'^(?:[A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+$')


class StoredOllamaTarget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: Literal['ollama']
    model: str = Field(max_length=200, pattern=OLLAMA_MODEL_PATTERN)


class StoredBranchConfig(BranchConfig):
    llm: StoredOpenRouterTarget | StoredCloudflareTarget | StoredGroqTarget | StoredOllamaTarget | None = None
    manual: bool | None = None


@preferences_router.get('/defaults')
def defaults(request: Request):
    return request.app.state.service.research.store.defaults()


@preferences_router.put('/defaults')
def save_defaults(body: BranchConfig, request: Request):
    return request.app.state.service.research.store.save_defaults(body.model_dump(exclude_none=True))


class NodePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    understood: bool | None = None


class RetryInput(BaseModel):
    selected_tab: str | None = Field(default=None, max_length=500)

class VisibilityInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    hidden: bool


class GraphPoint(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    x: float = Field(ge=-1_000_000, le=1_000_000)
    y: float = Field(ge=-1_000_000, le=1_000_000)

class ReadingMark(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: int = Field(ge=0, le=100_000_000)
    end: int = Field(ge=1, le=100_000_000)
    text: str = Field(min_length=1, max_length=20_000)

    @model_validator(mode='after')
    def valid_range(self):
        if self.end <= self.start:
            raise ValueError('The reading mark must have a nonempty range.')
        return self


class ReadingMarkInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mark: ReadingMark | None


class ChildLinkInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    excerpt: Question
    mark: ReadingMark


class ChildrenInput(BaseModel):
    questions: list[Question] = Field(min_length=1, max_length=20)
    titles: list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = Field(default_factory=list, max_length=20)
    excerpt: str = Field(default='', max_length=20_000)
    config: BranchConfig = Field(default_factory=BranchConfig)
    files: list[str] = Field(default_factory=list, max_length=20)
    parent_reading_mark: ReadingMark | None = None

    # The visible Selection string and the DOM Range text are different for KaTeX
    # (hidden MathML/TeX) and block boundaries. Keep both; their strings need not match.


class ManualChildInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: Question
    answer: str = Field(min_length=1, max_length=1_000_000)
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    excerpt: str = Field(default='', max_length=20_000)
    parent_reading_mark: ReadingMark | None = None

    @field_validator('answer')
    @classmethod
    def nonblank_answer(cls, raw):
        if not raw.strip():
            raise ValueError('Nhập câu trả lời trước khi lưu node.')
        return raw

    @model_validator(mode='after')
    def mark_requires_excerpt(self):
        if self.parent_reading_mark is not None and not self.excerpt.strip():
            raise ValueError('Chọn đoạn trích ở node cha để tạo liên kết.')
        return self


class GraphCamera(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    x: float = Field(ge=-10_000_000, le=10_000_000)
    y: float = Field(ge=-10_000_000, le=10_000_000)
    zoom: float = Field(ge=0.1, le=4)


class GraphLayoutPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    positions: dict[str, GraphPoint] | None = Field(default=None, max_length=10000)
    camera: GraphCamera | None = None
    collapsed: list[str] | None = Field(default=None, max_length=10000)
    snap: bool | None = None
    wheel_zoom: bool | None = None
    mode: Literal['select', 'hand'] | None = None
    move_subtree: bool | None = None


def research(request, cid):
    request.app.state.service.conversation(cid)
    return request.app.state.service.research


@router.get('')
def nodes(cid: str, request: Request):
    rows = research(request, cid).store.list(cid)
    return [{k: v for k, v in row.items() if k not in ('answer', 'partial', 'config', 'reading_mark', 'excerpt_mark')} for row in rows]


@router.post('/import')
def import_answer(cid: str, body: RootInput, request: Request):
    return research(request, cid).store.import_answer(cid, body.message_id)


@router.post('/import-realtime/{event_id}')
def import_realtime_answer(cid: str, event_id: int, request: Request):
    return research(request, cid).store.import_realtime_answer(cid, event_id)


@router.get('/{nid}/layout')
def graph_layout(cid: str, nid: str, request: Request):
    return research(request, cid).store.graph_layout(cid, nid)


@router.patch('/{nid}/layout')
def save_graph_layout(cid: str, nid: str, body: GraphLayoutPatch, request: Request):
    return research(request, cid).store.save_graph_layout(cid, nid, body.model_dump(exclude_none=True))


@router.get('/{nid}')
def node(cid: str, nid: str, request: Request):
    manager = research(request, cid)
    result = manager.store.get(cid, nid)
    with manager.service.lock:
        job = manager.service.jobs.get('research-' + nid)
        if result['status'] == 'working' and job:
            result.update(partial=job['partial'], detail=job['detail'])
    result['markdown'] = browser_markdown(result['answer'])
    result['branch_marks'] = manager.store.branch_marks(cid, nid)
    from .research_attachments import list_attachments
    result['attachments'] = list_attachments(manager.service, cid, nid)
    return result


@router.get('/{nid}/export')
def export_answer(cid: str, nid: str, request: Request, format: str = 'md'):
    node = research(request, cid).store.get(cid, nid)
    if node['status'] != 'done' or not node['answer'].strip():
        raise KeyError('Answer not found')
    return answer_download(node['answer'], format, request.app.state.answer_worker, title=node['title'])


@router.post('/{nid}/capture-answer')
def capture_answer(cid: str, nid: str, request: Request):
    from .screen import capture_research_answer

    manager = research(request, cid)
    manager.service.llm_settings(cid, 'research').require_llm_attachments()
    node = manager.store.get(cid, nid)
    if node['status'] != 'done' or not node['answer'].strip():
        raise ValueError('Chờ node cha trả lời xong trước khi chụp ảnh.')
    folder = manager.service.conversation(cid)
    origin = str(request.base_url).rstrip('/')
    path = capture_research_answer(folder.screenshots_dir, origin, request.headers.get('X-RTC-Tab', ''), nid)
    return {'path': path.relative_to(folder.folder).as_posix(), 'name': path.name, 'type': 'image/png'}


@router.get('/{nid}/attachments/{position}')
def attachment(cid: str, nid: str, position: int, request: Request):
    from .research_attachments import read_attachment
    name, content = read_attachment(research(request, cid).service, cid, nid, position)
    return Response(content, media_type=mimetypes.guess_type(name)[0] or 'application/octet-stream',
                    headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name, safe='')})

@router.put('/{nid}/reading-mark')
def save_reading_mark(cid: str, nid: str, body: ReadingMarkInput, request: Request):
    return research(request, cid).store.update(cid, nid, reading_mark=body.mark.model_dump() if body.mark else None)


@router.put('/{nid}/child-links/{child_id}')
def link_child(cid: str, nid: str, child_id: str, body: ChildLinkInput, request: Request):
    return research(request, cid).store.link_child(cid, nid, child_id, body.excerpt, body.mark.model_dump())

@router.put('/{nid}/source')
def save_source(cid: str, nid: str, body: ResponseSourceInput, request: Request):
    return research(request, cid).store.update_response_source(cid, body.model_dump(), nid=nid)


@router.post('/{nid}/recopy')
def recopy_answer(cid: str, nid: str, request: Request):
    from .recopy import refresh_answer
    return refresh_answer(research(request, cid).service, cid, nid=nid, return_tab=request.headers.get('X-RTC-Tab', ''))


@router.post('/{nid}/children')
def children(cid: str, nid: str, body: ChildrenInput, request: Request):
    return research(request, cid).children(cid, nid, body.model_dump(exclude_none=True))


@router.post('/{nid}/manual-child', status_code=201)
def manual_child(cid: str, nid: str, body: ManualChildInput, request: Request):
    return research(request, cid).store.add_manual_child(cid, nid, **body.model_dump())


@router.post('/{nid}/chatgpt-branch')
def create_chatgpt_branch(cid: str, nid: str, request: Request):
    return research(request, cid).create_chatgpt_branch(cid, nid, return_tab=request.headers.get('x-rtc-tab', ''))


@router.post('/{nid}/open-chatgpt')
def open_chatgpt_response(cid: str, nid: str, request: Request):
    from caption.chatgpt_navigation import open_response
    Settings.load().require_chatgpt()
    node = research(request, cid).store.get(cid, nid)
    if node['status'] != 'done':
        raise ValueError('Chờ câu trả lời hoàn tất trước khi mở nguồn ChatGPT.')
    return open_response(node['response_conversation_url'], node['response_position'])


@router.patch('/{nid}')
def update(cid: str, nid: str, body: NodePatch, request: Request):
    store = research(request, cid).store
    node = store.get(cid, nid)
    if body.understood and node['status'] != 'done':
        raise ValueError('Wait for the answer before marking it understood.')
    return store.update(cid, nid, **body.model_dump(exclude_none=True))


@router.post('/{nid}/cancel')
def cancel(cid: str, nid: str, request: Request):
    return research(request, cid).cancel(cid, nid)

@router.put('/{nid}/visibility')
def visibility(cid: str, nid: str, body: VisibilityInput, request: Request):
    return research(request, cid).store.set_hidden(cid, nid, body.hidden)


@router.delete('/{nid}')
def delete_node(cid: str, nid: str, request: Request):
    return research(request, cid).delete(cid, nid)


@router.post('/{nid}/retry')
def retry(cid: str, nid: str, body: RetryInput, request: Request):
    return research(request, cid).retry(cid, nid, body.selected_tab)
