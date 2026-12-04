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
            nav.get_by_role('button', name='Hỏi đáp', exact=True).click()
            chat = page.locator('.workspace')
            expect(chat.locator('.question-marker')).to_have_count(6)
            top = expect_jump(page, chat, 'Chat question 2?')
            fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'New answer while reading')
            expect(chat.get_by_text('New answer while reading', exact=True)).to_have_count(1)
            assert abs(chat.locator('.chat-scroll').evaluate('el => el.scrollTop') - top) < 2
            nav.get_by_role('button', name='Hỏi đáp trực tiếp', exact=True).click()
            realtime = page.get_by_role('region', name='Hỏi đáp trực tiếp')
            expect(realtime.locator('.question-marker')).to_have_count(6)
            expect_jump(page, realtime, 'Realtime question 4?')
            page.get_by_role('button', name='Cài đặt Hỏi đáp trực tiếp', exact=True).click()
            expect(page.get_by_label('Tự cuộn hỏi đáp', exact=True)).not_to_be_checked()
            expect(page.get_by_label('Tự cuộn Tóm tắt', exact=True)).to_be_checked()
            page.keyboard.press('Escape')

            sidebar = page.locator('.sidebar')
            show_sidebar = page.get_by_role('button', name='Mở danh sách hội thoại', exact=True)
            page.get_by_role('button', name='Thu gọn thanh hội thoại', exact=True).click()
            expect(sidebar).to_be_hidden()
            main_width = page.locator('main').bounding_box()['width']
            show_sidebar.hover()
            expect(sidebar.get_by_label('Tìm cuộc hội thoại')).to_be_visible()
            sidebar.locator('.conversation-select').first.hover()
            assert page.locator('main').bounding_box()['width'] == main_width
            page.get_by_role('button', name='Tập trung đọc', exact=True).hover()
            expect(sidebar).to_be_hidden()
            show_sidebar.click()
            sidebar.get_by_role('button', name='Ghim thanh hội thoại', exact=True).click()
            page.reload()
            expect(sidebar.locator('.conversation-select').first).to_be_visible()

            page.get_by_role('button', name='Tập trung đọc', exact=True).click()
            expect(sidebar).to_be_hidden()
            show_sidebar.click()
            sidebar.get_by_role('button', name='Ghim thanh hội thoại', exact=True).click()
            expect(sidebar).to_be_visible()
            expect(page.get_by_role('button', name='Thoát tập trung', exact=True)).to_have_attribute('aria-pressed', 'true')
            sidebar.get_by_role('button', name='Thu gọn thanh hội thoại', exact=True).click()
            expect(sidebar).to_be_hidden()
            for tab, label in [('Hỏi đáp', 'Câu hỏi ở tab Hỏi đáp'), ('Hỏi đáp trực tiếp', 'Câu hỏi ở tab Hỏi đáp trực tiếp')]:
                nav.get_by_role('button', name=tab, exact=True).click()
                composer = page.get_by_label(label, exact=True)
                reveal = page.get_by_role('button', name='Mở ô nhập câu hỏi', exact=True)
                expect(composer).to_be_hidden()
                dock_left = page.locator('.reading-composer:not(.regular)').evaluate('el => el.getBoundingClientRect().left')
                button = reveal.bounding_box()
                assert button['width'] >= 44 and button['height'] >= 44
                assert 0 <= button['x'] - dock_left <= 16
                assert reveal.evaluate("el => getComputedStyle(el, '::after').animationName") == 'none'
                reveal.hover()
                expect(composer).to_be_visible()
                assert composer.bounding_box()['x'] >= button['x'] + button['width']
                composer.hover()
                expect(composer).to_be_visible()
                page.get_by_role('button', name='Thoát tập trung', exact=True).hover()
                expect(composer).to_be_hidden()
                reveal.press('Enter')
                expect(composer).to_be_focused()
                composer.fill('Draft kept while reading')
                page.get_by_role('button', name='Thoát tập trung', exact=True).hover()
                expect(composer).to_be_visible()
                composer.press('Escape')
                expect(composer).to_be_hidden()
                reveal.click()
                expect(composer).to_have_value('Draft kept while reading')
            page.emulate_media(reduced_motion='no-preference')
            assert reveal.evaluate("el => getComputedStyle(el, '::after').animationName") == 'reading-composer-pulse'
            page.get_by_role('button', name='Thoát tập trung', exact=True).click()
            expect(sidebar).to_be_visible()

            page.set_viewport_size({'width': 540, 'height': 720})
            page.goto(base + '/?realtime_popup=' + fixture.cid)
            expect_jump(page, page.get_by_role('region', name='Hỏi đáp trực tiếp'), 'Realtime question 3?')
            browser.close()
        print('Question navigation, sidebar peek and pin, and both reading-mode composers passed.')
    finally:
        server.should_exit = True
        thread.join(10)
        fixture.tearDown()


if __name__ == '__main__':
    main()
