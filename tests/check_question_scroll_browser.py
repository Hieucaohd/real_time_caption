"""Question rail behavior in the two chat views and the realtime popup."""
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import expect, sync_playwright
from test_web_api import WebApiTests
from web_api.server import create_app


def expect_jump(page, scope, question):
    rail = scope.get_by_role('group', name='Đi tới câu hỏi')
    marker = rail.get_by_role('button', name=question, exact=False)
    marker.hover()
    expect(page.get_by_role('tooltip')).to_have_text(question)
    marker.click()
    expect(page.get_by_role('tooltip')).to_have_count(0)
    page.wait_for_function('''text => {
        const question = [...document.querySelectorAll('[data-question-id]')]
            .find(item => item.querySelector('.user-text').textContent === text);
        if (!question) return false;
        const viewport = question.closest('.chat-scroll').getBoundingClientRect();
        const offset = question.getBoundingClientRect().top - viewport.top;
        return offset >= 0 && offset < 20;
    }''', arg=question)
    return scope.locator('.chat-scroll').evaluate('element => element.scrollTop')


def main():
    fixture = WebApiTests()
    fixture.setUp()
    rt_store = fixture.service.realtime_chat.store
    answer = '\n\n'.join(f'Paragraph {index} of a longer answer used to exercise scrolling.' for index in range(25))
    for index in range(1, 7):
        fixture.service.store.add_message(fixture.cid, 'user', 'You', f'Chat question {index}?')
        fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', answer)
        event = rt_store.create(fixture.cid, 'chat', f'Realtime question {index}?')
        rt_store.update(event, 'done', answer)
    summary = rt_store.create(fixture.cid, 'summary')
    rt_store.update(summary, 'done', answer)
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline
            time.sleep(.05)
        base = f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}'
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 900}, reduced_motion='reduce')
            page.route('**/api/chrome-tabs', lambda route: route.fulfill(json=[
                {'key': 'fixture', 'title': 'ChatGPT', 'label': 'ChatGPT', 'url': 'https://chatgpt.com/', 'focused': False}]))
            page.goto(base)
            nav = page.locator('nav')
            nav.get_by_role('button', name='Chat', exact=True).click()
            chat = page.locator('.workspace')
            expect(chat.locator('.question-marker')).to_have_count(6)
            top = expect_jump(page, chat, 'Chat question 2?')
            fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'New answer while reading')
            expect(chat.get_by_text('New answer while reading', exact=True)).to_have_count(1)
            assert abs(chat.locator('.chat-scroll').evaluate('el => el.scrollTop') - top) < 2
            nav.get_by_role('button', name='Chat realtime', exact=True).click()
            realtime = page.get_by_role('region', name='Hỏi đáp realtime')
            expect(realtime.locator('.question-marker')).to_have_count(6)
            expect_jump(page, realtime, 'Realtime question 4?')
            expect(realtime.get_by_label('Tự cuộn Chat', exact=True)).not_to_be_checked()
            expect(page.get_by_label('Tự cuộn Tóm tắt', exact=True)).to_be_checked()
            page.set_viewport_size({'width': 540, 'height': 720})
            page.goto(base + '/?realtime_popup=' + fixture.cid)
            expect_jump(page, page.get_by_role('region', name='Hỏi đáp realtime'), 'Realtime question 3?')
            browser.close()
        print('Question rail showed previews, jumped to questions, and preserved reading position in Chat and Chat realtime.')
    finally:
        server.should_exit = True
        thread.join(10)
        fixture.tearDown()


if __name__ == '__main__':
    main()
