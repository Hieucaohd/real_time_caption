"""First-run profile and Free/Paid controls in Chrome, using an isolated settings file."""
from workspace_navigation import tab_button, toggle_tab_settings
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import expect, sync_playwright

from caption.settings import Settings
from caption.chatgpt import ChatGPTLoginRequired, ChatGPTLoginUnverified
from test_web_api import WebApiTests
from web_api.server import create_app


def main():
    fixture = WebApiTests()
    fixture.setUp()
    settings = Settings.load()
    settings.chatgpt_plan = settings.chatgpt_login_status = ''
    settings.chat_new_chat = True  # This check never needs a ChatGPT tab scan.
    settings.chat_screenshot = True
    settings.save()
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'Parent answer')
    fixture.service.research.store.import_answer(fixture.cid, mid)
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() >= deadline:
                raise RuntimeError('Test server did not start')
            time.sleep(.05)
        with sync_playwright() as p, patch('web_api.server.chatgpt.require_browser_login') as login:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':900})
            page.route('**/api/chrome-tabs', lambda r: r.fulfill(json=[{'key':'tab', 'title':'Test tab'}]))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            dialog = page.get_by_role('dialog', name='Thiết lập hỏi đáp')
            button = dialog.get_by_role('button', name='Lưu và tiếp tục')
            expect(dialog).to_be_visible()
            expect(button).to_be_disabled()
            dialog.get_by_label('Gói ChatGPT').select_option('free')
            expect(dialog.get_by_text('Với gói Free', exact=False)).to_be_visible()
            expect(dialog.get_by_label('Cách gửi câu hỏi')).to_have_value('chatgpt')
            expect(dialog.get_by_role('combobox')).to_have_count(2)
            expect(button).to_be_enabled()
            legacy = '**/api/chatgpt/login-status'
            page.route(legacy, lambda r: r.fulfill(status=405, json={'detail': 'Method Not Allowed'}))
            button.click()
            expect(dialog.get_by_role('alert')).to_contain_text('Backend chưa hỗ trợ kiểm tra đăng nhập')
            page.unroute(legacy)
            login.side_effect = ChatGPTLoginRequired()
            button.click()
            expect(dialog).to_have_count(0)
            expect(page.get_by_role('status').filter(has_text='Chưa đăng nhập ChatGPT trên Chrome')).to_be_visible()
            assert login.call_count == 1
            assert Settings.load().chatgpt_login_status == 'signed_out'
            page.reload()
            tab_button(page, 'Hỏi đáp').click()
            expect(dialog).to_have_count(0)
            expect(page.get_by_label('Câu hỏi ở tab Hỏi đáp', exact=True)).to_be_disabled()
            expect(page.get_by_label('Nguồn bản ghi', exact=True)).to_have_value('windows')
            expect(page.get_by_role('button', name='Bắt đầu / Tiếp tục', exact=True)).to_be_enabled()
            tab_button(page, 'Hỏi đáp trực tiếp').click()
            expect(page.get_by_role('button', name='Bắt đầu', exact=True)).to_be_disabled()
            tab_button(page, 'Tóm tắt').click()
            expect(page.get_by_role('button', name='Tạo bản tóm tắt', exact=True)).to_be_disabled()
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            manual = page.get_by_role('dialog', name='Tạo nhánh con', exact=True)
            expect(manual.get_by_role('textbox', name='Câu trả lời', exact=True)).to_be_visible()
            expect(manual.get_by_role('button', name='Gửi câu hỏi bằng AI', exact=True)).to_have_count(0)
            manual.get_by_role('button', name='Đóng tạo nhánh', exact=True).click()
            page.get_by_role('button', name='Mở cài đặt ChatGPT').click()
            settings_status = page.locator('.modal-body').get_by_role('status')
            expect(settings_status.filter(has_text='Chưa đăng nhập')).to_be_visible()
            expect(page.get_by_role('option', name='Đã đăng nhập', exact=True)).to_have_count(0)
            login.side_effect = ChatGPTLoginUnverified()
            page.get_by_role('button', name='Kiểm tra trên Chrome').click()
            expect(settings_status.get_by_text('Chưa xác nhận được đăng nhập', exact=True)).to_be_visible()
            assert Settings.load().chatgpt_login_status == 'unknown'
            mic = page.get_by_label('Nguồn bản ghi trong cài đặt').locator('option[value=chatgpt]')
            expect(mic).to_have_js_property('disabled', True)
            login.side_effect = None
            page.get_by_role('button', name='Kiểm tra trên Chrome').click()
            expect(settings_status.get_by_text('Đã đăng nhập', exact=True)).to_be_visible()
            expect(mic).to_have_js_property('disabled', False)
            page.get_by_role('button', name='Đóng cài đặt', exact=True).click()
            expect(page.get_by_label('Gói ChatGPT')).to_have_count(0)
            tab_button(page, 'Hỏi đáp').click()
            expect(page.get_by_label('Câu hỏi ở tab Hỏi đáp', exact=True)).to_be_enabled()
            for name in ('Đính kèm tệp', 'Chụp màn hình'):
                expect(page.get_by_role('button', name=name, exact=True)).to_be_disabled()
            composer = page.locator('.chat-composer textarea')
            composer.evaluate('''el => {
                const data = new DataTransfer();
                data.items.add(new File(['image'], 'clipboard.png', {type: 'image/png'}));
                el.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, clipboardData: data}));
            }''')
            sent = []
            def send(route):
                sent.append(route.request.post_data_json)
                route.fulfill(json={'id': 'test', 'status': 'queued'})
            page.route('**/api/conversations/*/jobs', send)
            composer.fill('Text still works on Free')
            page.get_by_role('button', name='Gửi', exact=True).click()
            expect(composer).to_have_value('')
            assert sent[0]['files'] == []
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp')
            expect(page.get_by_role('checkbox', name='Tự chụp màn hình', exact=True)).to_be_disabled()
            tab_button(page, 'Hỏi đáp trực tiếp').click()
            expect(page.get_by_role('button', name='Đính kèm tệp', exact=True)).to_be_disabled()
            expect(page.get_by_role('button', name='Chụp màn hình', exact=True)).to_be_disabled()
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            page.get_by_role('button', name='Gửi câu hỏi bằng AI', exact=True).click()
            branch = page.get_by_role('dialog', name='Tạo nhánh con')
            expect(branch.get_by_role('button', name='Đính kèm tệp', exact=True)).to_be_disabled()
            expect(branch.get_by_role('checkbox', name='Tự chụp màn hình', exact=True)).to_be_disabled()
            branch.get_by_role('button', name='Đóng tạo nhánh').click()

            page.get_by_role('button', name='Cài đặt', exact=True).click()
            expect(page.get_by_label('Gói ChatGPT')).to_have_value('free')
            expect(settings_status.get_by_text('Đã đăng nhập', exact=True)).to_be_visible()
            page.get_by_label('Gói ChatGPT').select_option('pro')
            page.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            expect(page.get_by_label('Gói ChatGPT')).to_have_count(0)
            tab_button(page, 'Hỏi đáp').click()
            expect(page.get_by_role('button', name='Đính kèm tệp', exact=True)).to_be_enabled()
            expect(page.get_by_role('button', name='Chụp màn hình', exact=True)).to_be_enabled()
            assert Settings.load().chatgpt_plan == 'pro'
            assert Settings.load().chatgpt_login_status == 'signed_in'
            assert login.call_count == 3

            settings = Settings.load()
            settings.chatgpt_plan = settings.chatgpt_login_status = ''
            settings.save()
            login.side_effect = ChatGPTLoginUnverified()
            page.reload()
            dialog.get_by_label('Gói ChatGPT').select_option('plus')
            button.click()
            expect(dialog).to_have_count(0)
            expect(page.get_by_role('alert')).to_contain_text('Chưa xác nhận được đăng nhập ChatGPT')
            expect(page.get_by_role('button', name='Bắt đầu / Tiếp tục', exact=True)).to_be_enabled()
            assert Settings.load().chatgpt_login_status == 'unknown'
            browser.close()
        print('ChatGPT profile browser checks passed: setup, reload, Free controls, Settings, Pro controls.')
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        fixture.tearDown()


if __name__ == '__main__':
    main()
