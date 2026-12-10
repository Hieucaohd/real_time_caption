from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Request, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from caption import defaults
from .server_math import browser_markdown

router = APIRouter(prefix='/api/conversations/{cid}/realtime-chat')

# Realtime refreshes the same saved answers every second. Bound the cache by
# both entry count and input size so long conversations do not keep large replies alive.
_cached_markdown = lru_cache(maxsize=256)(browser_markdown)


def _browser_events(events):
    result = []
    for event in events:
        answer = event['answer']
        if event['kind'] in ('chat', 'summary') and answer:
            render = _cached_markdown if len(answer) <= 16_384 else browser_markdown
            markdown = render(answer)
            if markdown != answer:
                event = {**event, 'markdown': markdown}
        result.append(event)
    return result


def _browser_state(state):
    return {**state, 'events': _browser_events(state['events'])}


class RealtimeConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    selected_tab: str = Field(default='', max_length=500)
    selected_tab_title: str = Field(default='', max_length=500)
    summary_tab: str = Field(default='', max_length=500)
    summary_tab_title: str = Field(default='', max_length=500)
    interval: int = Field(default=30, ge=5, le=3600)
    prompt: str = Field(default='', max_length=200)
    actions_prompt: str | None = Field(default=None, min_length=1, max_length=200_000)
    summary_prompt: str | None = Field(default=None, min_length=1, max_length=200_000)
    actions_template: str = Field(default='', max_length=200)
    summary_template: str = Field(default='', max_length=200)
    power: int = Field(default=-1, ge=-1, le=2)
    reply_power: int = Field(default_factory=lambda: defaults.get('realtime_chat', 'reply_power'), ge=-1, le=2)
    # Missing in older settings/archives: inherit their shared Power once.
    summary_power: int | None = Field(default=None, ge=-1, le=2)
    max_lines: int = Field(default=300, ge=0, le=1_000_000)
    attach_transcript: bool = True
    attach_history: bool = False
    screenshot: bool = True
    chat_auto_scroll: bool = Field(default_factory=lambda: defaults.get('realtime_chat', 'chat_auto_scroll'))
    summary_auto_scroll: bool = Field(default_factory=lambda: defaults.get('realtime_chat', 'summary_auto_scroll'))
    new_chat: bool = False

    @model_validator(mode='before')
    @classmethod
    def migrate_scroll_preference(cls, values):
        return defaults.realtime_scroll_preferences(values) if isinstance(values, dict) else values


class RealtimeMessage(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    message: str = Field(default='', max_length=100_000)
    action_id: str = Field(default='', max_length=100)
    files: list[str] = Field(default_factory=list, max_length=20)


class RealtimeRetry(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    failure_id: str = Field(min_length=1, max_length=100)


@router.get('')
def state(cid: str, request: Request):
    return _browser_state(request.app.state.service.realtime_chat.state(cid))


@router.get('/history')
def history(cid: str, request: Request, before: int = Query(gt=0)):
    service = request.app.state.service
    service.conversation(cid)
    return _browser_events(service.realtime_chat.store.history(cid, before))


@router.put('/settings')
def save(cid: str, config: RealtimeConfig, request: Request, remember: bool = True):
    return request.app.state.service.realtime_chat.save(cid, config.model_dump(exclude_unset=True), remember=remember)


@router.post('/start')
def start(cid: str, config: RealtimeConfig, request: Request):
    service = request.app.state.service.realtime_chat
    return _browser_state(service.start(cid, config.model_dump(exclude_unset=True), request.headers.get('X-RTC-Tab', '')))


@router.post('/stop')
def stop(cid: str, request: Request):
    request.app.state.service.realtime_chat.stop(cid)
    return _browser_state(request.app.state.service.realtime_chat.state(cid))


@router.post('/messages')
def send(cid: str, message: RealtimeMessage, request: Request):
    return request.app.state.service.realtime_chat.send(cid, message.message, message.files, message.action_id)


@router.post('/retry/{kind}', status_code=202)
def retry(cid: str, kind: Literal['actions', 'chat', 'summary'], body: RealtimeRetry, request: Request):
    service = request.app.state.service
    return service.realtime_chat.retry(cid, kind, body.failure_id, request.headers.get('X-RTC-Tab', ''))
