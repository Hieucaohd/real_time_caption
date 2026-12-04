"""Exercise both web languages with an isolated backend and no provider calls."""
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import expect, sync_playwright

from caption.settings import Settings
from test_web_api import WebApiTests
from web_api.server import create_app


def main():
    fixture = WebApiTests()
    fixture.setUp()
    try:
        profile = Settings.load()
        profile.web_language = 'vi'
        profile.chat_new_chat = True  # No Chrome scan or provider requests in this test.
        profile.save()
        fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'A saved answer.', kind='chat')
        server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() > deadline:
                    raise RuntimeError('The isolated web server did not start')
                time.sleep(.05)
            base = f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}'
            with patch('web_api.service.chatgpt.list_chrome_chatgpt_tabs', return_value=[]), sync_playwright() as p:
                browser = p.chromium.launch(channel='chrome', headless=True)
                context = browser.new_context(viewport={'width': 1440, 'height': 1000})
                page = context.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base)
                vi_tabs = ['Bản ghi', 'Hỏi đáp', 'Nghiên cứu theo nhánh', 'Tóm tắt',
                           'Bản dịch', 'Từ vựng', 'Hỏi đáp trực tiếp']
                en_tabs = ['Transcript', 'Chat', 'Branch research', 'Summary',
                           'Translation', 'Vocabulary', 'Realtime chat']

                def verify_tabs(language, tabs, first, last, save_settings, send):
                    expect(page.locator('html')).to_have_attribute('lang', language)
                    expect(page.locator('nav button')).to_have_text(tabs)
                    for label in tabs:
                        page.locator('nav').get_by_role('button', name=label, exact=True).click()
                        gear = first.format(label)
                        page.get_by_role('button', name=gear, exact=True).click()
                        expect(page.get_by_role('dialog', name=gear, exact=True)).to_be_visible()
                        page.keyboard.press('Escape')
                        bell = last.format(label)
                        page.get_by_role('button', name=bell, exact=True).click()
                        expect(page.get_by_role('dialog', name=bell, exact=True)).to_be_visible()
                        page.keyboard.press('Escape')
                    page.locator('nav').get_by_role('button', name=tabs[1], exact=True).click()
                    expect(page.get_by_role('button', name=send, exact=True)).to_be_visible()
                    expect(page.locator('.message.bot')).to_contain_text('A saved answer.')
                    page.get_by_role('button', name=first.format(tabs[1]), exact=True).click()
                    expect(page.get_by_role('button', name=save_settings, exact=True)).to_be_visible()
                    page.keyboard.press('Escape')

                verify_tabs('vi', vi_tabs, 'Cài đặt {}', 'Thông báo {}', 'Lưu cài đặt hỏi đáp', 'Gửi')
                page.get_by_role('button', name='Cài đặt', exact=True).click()
                language_input = page.get_by_role('combobox', name='Ngôn ngữ giao diện')
                language_input.select_option('en')
                save = page.get_by_role('button', name='Lưu cài đặt', exact=True)
                page.route('**/api/settings', lambda route: route.fulfill(status=422, json={
                    'detail': [{'type': 'extra_forbidden', 'loc': ['body', 'web_language'],
                                'msg': 'Extra inputs are not permitted'}],
                }))
                save.click()
                expect(page.get_by_role('alert')).to_contain_text('Backend đang chạy bản cũ')
                expect(language_input).to_have_value('en')
                expect(page.locator('html')).to_have_attribute('lang', 'vi')
                page.unroute('**/api/settings')
                save.click()
                verify_tabs('en', en_tabs, '{} settings', '{} notifications', 'Save chat settings', 'Send')
                expect(page).to_have_title('Real-time Caption')
                assert Settings.load().web_language == 'en'
                assert fixture.client.patch('/api/settings', json={'web_language': 'invalid'},
                                            headers=fixture.headers).status_code == 422

                popup = context.new_page()
                popup.goto(f'{base}/?realtime_popup={fixture.cid}')
                expect(popup.get_by_label('Popup font size')).to_be_visible()
                other_context = browser.new_context()
                reopened = other_context.new_page()
                reopened.goto(base)
                expect(reopened.locator('nav button')).to_have_text(en_tabs)
                page.get_by_role('button', name='Settings', exact=True).click()
                page.get_by_role('combobox', name='Interface language').select_option('vi')
                page.get_by_role('button', name='Save settings', exact=True).click()
                expect(page.locator('nav button')).to_have_text(vi_tabs)
                expect(popup.get_by_label('Cỡ chữ cửa sổ nổi')).to_be_visible()
                expect(reopened.locator('nav button')).to_have_text(vi_tabs)
                assert Settings.load().web_language == 'vi'
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(10)
    finally:
        fixture.tearDown()
    print('Both interface languages, settings persistence, and synchronization with the realtime popup passed.')


if __name__ == '__main__':
    main()
