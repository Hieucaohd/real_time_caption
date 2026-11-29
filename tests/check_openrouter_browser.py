"""Check provider setup and text-only controls in an isolated Chrome."""
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_web_api import WebApiTests
from caption.settings import DEFAULT_OPENROUTER_MODEL, Settings
from web_api.server import create_app


def main():
    fixture = WebApiTests()
    fixture.setUp()
    settings = Settings.load()
    settings.chatgpt_plan = settings.chatgpt_login_status = ''
    settings.save()
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'A parent answer.')
    fixture.service.research.store.import_answer(fixture.cid, mid)
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 8
        while not server.started:
            assert time.monotonic() < deadline, 'Server did not start'
            time.sleep(.04)
        with patch('caption.chatgpt.list_chrome_chatgpt_tabs', side_effect=AssertionError('Unexpected Chrome scan')), sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.route('**/api/openrouter/models', lambda route: route.fulfill(json=[{'id': 'vendor/test:free', 'name': 'Test model'}]))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            page.get_by_role('button', name='Dùng OpenRouter', exact=True).click()
            provider = page.get_by_role('combobox', name='Cách gửi câu hỏi', exact=True)
            provider.select_option('openrouter')
            expect(page.get_by_role('combobox', name='Mô hình OpenRouter', exact=True)).to_have_value(DEFAULT_OPENROUTER_MODEL)
            page.get_by_role('button', name='Tải model', exact=True).click()
            expect(page.locator('#openrouter-models option')).to_have_count(1)
            page.get_by_label('OpenRouter API key', exact=True).fill('browser-test-only')
            page.get_by_role('button', name='Save settings', exact=True).click()
            expect(provider).to_have_count(0)
            nav = page.locator('nav')
            nav.get_by_role('button', name='Chat', exact=True).click()
            expect(page.locator('.chat-composer textarea')).to_be_enabled()
            expect(page.get_by_role('button', name='Attach files', exact=True)).to_be_disabled()
            expect(page.get_by_role('button', name='Screenshot', exact=True)).to_be_disabled()
            page.locator('.chat-settings summary').click()
            expect(page.get_by_label('chat ChatGPT tab', exact=True)).to_have_count(0)
            nav.get_by_role('button', name='Summary', exact=True).click()
            expect(page.get_by_role('button', name='Summarize', exact=True)).to_be_enabled()
            expect(page.get_by_label('summary ChatGPT tab', exact=True)).to_have_count(0)
            nav.get_by_role('button', name='New words', exact=True).click()
            page.locator('.vocab-input textarea').fill('hello')
            expect(page.get_by_role('button', name='Translate words', exact=True)).to_be_enabled()
            nav.get_by_role('button', name='Nghiên cứu theo nhánh', exact=True).click()
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            dialog = page.locator('.branch-composer')
            dialog.get_by_label('Câu hỏi nhánh', exact=True).fill('Explain')
            expect(dialog.get_by_role('button', name='Xếp hàng 1 nhánh', exact=True)).to_be_enabled()
            expect(dialog.get_by_role('button', name='Mở tab ChatGPT mới', exact=True)).to_have_count(0)
            expect(dialog.get_by_role('button', name='Attach files', exact=True)).to_be_disabled()
            dialog.get_by_role('button', name='Đóng tạo nhánh', exact=True).click()
            nav.get_by_role('button', name='Chat realtime', exact=True).click()
            expect(page.get_by_role('button', name='Attach files', exact=True)).to_be_disabled()
            expect(page.get_by_label('Câu hỏi Chat realtime', exact=True)).to_be_enabled()
            assert not errors, errors
            browser.close()
        print('OpenRouter Settings and all five tabs verified in Chrome.')
    finally:
        server.should_exit = True
        thread.join(10)
        fixture.tearDown()


if __name__ == '__main__':
    main()
