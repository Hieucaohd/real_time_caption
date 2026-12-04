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
from caption.settings import API_PROVIDERS, DEFAULT_OPENROUTER_MODEL, Settings
from web_api.server import create_app


def check_provider(provider):
    cloudflare = provider == 'cloudflare'
    ollama = provider == 'ollama'
    key_label = {'cloudflare': 'Khóa API Cloudflare', 'openrouter': 'Khóa API OpenRouter', 'groq': 'Khóa API Groq'}.get(provider)
    alternate = {'cloudflare': '@cf/openai/gpt-oss-120b', 'groq': 'openai/gpt-oss-120b'}.get(provider)
    model_label = f'Mô hình {API_PROVIDERS[provider]}'
    account = '0123456789abcdef' * 2
    fixture = WebApiTests()
    fixture.setUp()
    settings = Settings.load()
    default_model = getattr(settings, f'{provider}_model')
    settings.chatgpt_plan = settings.chatgpt_login_status = ''
    settings.save()
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'A parent answer.')
    fixture.service.research.store.import_answer(fixture.cid, mid)
    if provider == 'openrouter':
        fixture.service.store.add_message(fixture.cid, 'bot', 'Vocabulary', '[{"word":"volume","translation":"thể tích"}]', kind='vocab')
        fixture.service.store.add_message(fixture.cid, 'bot', 'Vocabulary', '[{"word":"density","translation":"mật độ"}]', kind='vocab')
        fixture.service.store.add_message(fixture.cid, 'bot', 'Vocabulary', '[null, {"word":" "}]', kind='vocab')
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
            page.route('**/api/ollama/models', lambda route: route.fulfill(json=[{'id': 'local-assistant:4b'}]))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            setup = page.get_by_role('dialog', name='Thiết lập hỏi đáp', exact=True)
            setup.get_by_label('Cách gửi câu hỏi', exact=True).select_option(provider)
            save = setup.get_by_role('button', name='Lưu và tiếp tục', exact=True)
            expect(save).to_be_disabled()
            if ollama:
                expect(setup.get_by_label(model_label, exact=True)).to_have_value(default_model)
                expect(setup.locator('input[type=password]')).to_have_count(0)
                setup.get_by_label('URL máy chủ Ollama LAN', exact=True).fill('http://192.168.1.20:11434')
                setup.get_by_role('button', name='Tải danh sách mô hình', exact=True).click()
                expect(setup.locator('#ollama-lan-models option')).to_have_count(1)
                setup.get_by_label(model_label, exact=True).fill('local-assistant:4b')
            else:
                key = setup.get_by_label(key_label, exact=True)
                expect(key).to_have_attribute('required', '')
                key.fill('browser-test-only')
            if cloudflare:
                expect(save).to_be_disabled()
                setup.get_by_label('Mã tài khoản Cloudflare', exact=True).fill(account)
            elif provider == 'groq':
                expect(setup.get_by_label('Mã tài khoản Cloudflare', exact=True)).to_have_count(0)
            if alternate:
                model = setup.get_by_role('combobox', name=model_label, exact=True)
                expect(model).to_have_value(default_model)
                model.select_option(alternate)
            save.click()
            expect(setup).to_have_count(0)
            page.get_by_role('button', name='Cài đặt', exact=True).click()
            if cloudflare:
                expect(page.get_by_label('Mã tài khoản Cloudflare', exact=True)).to_have_value(account)
            elif provider == 'groq':
                expect(page.get_by_label('Mã tài khoản Cloudflare', exact=True)).to_have_count(0)
            elif ollama:
                expect(page.get_by_label('URL máy chủ Ollama LAN', exact=True)).to_have_value('http://192.168.1.20:11434/v1')
                expect(page.get_by_label(model_label, exact=True)).to_have_value('local-assistant:4b')
            else:
                expect(page.get_by_role('combobox', name='Mô hình OpenRouter', exact=True)).to_have_value(DEFAULT_OPENROUTER_MODEL)
                page.get_by_role('button', name='Tải danh sách mô hình', exact=True).click()
                expect(page.locator('#openrouter-models option')).to_have_count(1)
            if not ollama:
                expect(page.get_by_label(key_label, exact=True)).to_have_value('')
            if alternate:
                model = page.get_by_role('combobox', name=model_label, exact=True)
                expect(model).to_have_value(alternate)
                model.select_option(default_model)
                page.get_by_role('button', name='Lưu cài đặt', exact=True).click()
                expect(model).to_have_count(0)
                page.reload()
                page.get_by_role('button', name='Cài đặt', exact=True).click()
                expect(model).to_have_value(default_model)
            page.get_by_role('button', name='Đóng cài đặt', exact=True).click()
            nav = page.locator('nav')
            nav.get_by_role('button', name='Hỏi đáp', exact=True).click()
            expect(page.locator('.chat-composer textarea')).to_be_enabled()
            expect(page.get_by_role('button', name='Đính kèm tệp', exact=True)).to_be_disabled()
            expect(page.get_by_role('button', name='Chụp màn hình', exact=True)).to_be_disabled()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(page.get_by_label('Hỏi đáp · Tab ChatGPT', exact=True)).to_have_count(0)
            nav.get_by_role('button', name='Tóm tắt', exact=True).click()
            expect(page.get_by_role('button', name='Tạo bản tóm tắt', exact=True)).to_be_enabled()
            expect(page.get_by_label('Tab ChatGPT để tóm tắt', exact=True)).to_have_count(0)
            if ollama:
                detail_path = f'**/api/conversations/{fixture.cid}'

                def legacy_detail(route):
                    response = route.fetch()
                    data = response.json()
                    data.pop('llm_tab_targets')
                    data.pop('llm_tab_overrides')
                    route.fulfill(response=response, json=data)

                page.route(detail_path, legacy_detail)
                outdated = page.get_by_text('Backend đang chạy bản cũ.', exact=False)
                expect(outdated).to_be_visible()
                expect(page.get_by_text('Lưu Base URL và tên model Ollama LAN trong Settings để gửi câu hỏi.', exact=True)).to_have_count(0)
                expect(page.get_by_role('button', name='Tạo bản tóm tắt', exact=True)).to_be_disabled()
                page.unroute(detail_path, legacy_detail)
                expect(outdated).to_have_count(0)
                expect(page.get_by_role('button', name='Tạo bản tóm tắt', exact=True)).to_be_enabled()
            nav.get_by_role('button', name='Từ vựng', exact=True).click()
            page.get_by_role('textbox', name='Từ hoặc cụm từ cần tra').fill('hello')
            expect(page.get_by_role('button', name='Giải nghĩa từ', exact=True)).to_be_enabled()
            if provider == 'openrouter':
                cards = page.locator('.vocab-cards .vocab-card')
                expect(cards).to_have_count(2)
                expect(cards.locator('h3')).to_have_text(['volume', 'density'])
                exports = page.locator('.vocab-export-list')
                expect(exports).to_be_hidden()
                page.get_by_text('Xuất từ vựng', exact=True).click()
                expect(exports.get_by_role('listitem')).to_have_count(2)
                latest = exports.get_by_role('listitem').first
                expect(latest).to_contain_text('density')
                with page.expect_download() as report:
                    latest.get_by_role('link', name='MD', exact=True).click()
                assert '## density' in report.value.path().read_text(encoding='utf-8')
                expect(latest.get_by_role('link', name='DOCX', exact=True)).to_be_visible()
                expect(latest.get_by_role('link', name='PDF', exact=True)).to_be_visible()
            nav.get_by_role('button', name='Nghiên cứu theo nhánh', exact=True).click()
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            dialog = page.locator('.branch-composer')
            dialog.get_by_label('Câu hỏi nhánh', exact=True).fill('Explain')
            expect(dialog.get_by_role('button', name='Xếp hàng 1 nhánh', exact=True)).to_be_enabled()
            expect(dialog.get_by_role('button', name='Mở tab ChatGPT mới', exact=True)).to_have_count(0)
            expect(dialog.get_by_role('button', name='Đính kèm tệp', exact=True)).to_be_disabled()
            dialog.get_by_role('button', name='Đóng tạo nhánh', exact=True).click()
            nav.get_by_role('button', name='Hỏi đáp trực tiếp', exact=True).click()
            expect(page.get_by_role('button', name='Đính kèm tệp', exact=True)).to_be_disabled()
            expect(page.get_by_label('Câu hỏi ở tab Hỏi đáp trực tiếp', exact=True)).to_be_enabled()

            if provider == 'openrouter':
                nav.get_by_role('button', name='Tóm tắt', exact=True).click()
                advanced = page.locator('.llm-tab-settings')
                choose_provider = advanced.get_by_label('Cách gửi câu hỏi', exact=True)
                expect(choose_provider).to_be_hidden()
                page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
                advanced.locator('summary').click()
                expect(choose_provider).to_have_value('')
                choose_provider.select_option('ollama')
                advanced.get_by_label('Mô hình Ollama LAN', exact=True).fill('local-summary:4b')
                advanced.get_by_role('button', name='Lưu cấu hình AI', exact=True).click()
                expect(advanced).to_contain_text('Ollama LAN · local-summary:4b')
                expect(page.get_by_role('button', name='Tạo bản tóm tắt', exact=True)).to_be_disabled()
                fixture.post('/api/conversations', {'title': 'Independent lesson'})
                sidebar = page.locator('.conversation-list')
                sidebar.locator('.conversation-select').filter(has_text='Independent lesson').click()
                page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
                advanced.locator('summary').click()
                expect(choose_provider).to_have_value('')
                expect(page.get_by_role('button', name='Tạo bản tóm tắt', exact=True)).to_be_enabled()
                sidebar.locator('.conversation-select').filter(has_text='Shared lesson').click()
                page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
                advanced.locator('summary').click()
                expect(choose_provider).to_have_value('ollama')
                expect(advanced.get_by_label('Mô hình Ollama LAN', exact=True)).to_have_value('local-summary:4b')
                nav.get_by_role('button', name='Hỏi đáp', exact=True).click()
                expect(page.locator('.chat-composer textarea')).to_be_enabled()
                nav.get_by_role('button', name='Tóm tắt', exact=True).click()
                expect(choose_provider).to_be_hidden()
                page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
                advanced.locator('summary').click()
                expect(choose_provider).to_have_value('ollama')
                choose_provider.select_option('')
                advanced.get_by_role('button', name='Lưu cấu hình AI', exact=True).click()
                expect(page.get_by_role('button', name='Tạo bản tóm tắt', exact=True)).to_be_enabled()

            # Simulate a fresh profile whose bundle preselects this provider.
            fresh = Settings.load()
            setattr(fresh, f'{provider}_setup_complete', False)
            if ollama:
                fresh.ollama_base_url = ''
            else:
                setattr(fresh, f'{provider}_api_key', '')
            if cloudflare:
                fresh.cloudflare_account_id = ''
            fresh.save()
            page.reload()
            expect(setup.get_by_label('Cách gửi câu hỏi', exact=True)).to_have_value(provider)
            setup.get_by_role('button', name='Thiết lập sau' if cloudflare or ollama else 'Tiếp tục chưa có khóa', exact=True).click()
            expect(setup).to_have_count(0)
            blocked_tabs = ['Hỏi đáp', 'Nghiên cứu theo nhánh', 'Tóm tắt', 'Từ vựng', 'Hỏi đáp trực tiếp']
            for name in blocked_tabs:
                expect(nav.get_by_role('button', name=name, exact=True)).to_be_disabled()
            nav.get_by_role('button', name='Bản dịch', exact=True).click()
            expect(page.get_by_role('heading', name='Dịch bản ghi', exact=True)).to_be_visible()
            page.reload()
            expect(nav.get_by_role('button', name='Hỏi đáp', exact=True)).to_be_disabled()
            expect(setup).to_have_count(0)
            page.get_by_role('button', name='Mở cài đặt', exact=True).click()
            if ollama:
                page.get_by_label('URL máy chủ Ollama LAN', exact=True).fill('http://192.168.1.20:11434/v1')
            else:
                page.get_by_label(key_label, exact=True).fill('browser-test-only')
            if cloudflare:
                page.get_by_label('Mã tài khoản Cloudflare', exact=True).fill(account)
            page.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            for name in blocked_tabs:
                expect(nav.get_by_role('button', name=name, exact=True)).to_be_enabled()
            if provider == 'groq':
                page.get_by_role('button', name='Cài đặt', exact=True).click()
                page.get_by_label('Xóa Khóa API Groq đã lưu', exact=True).check()
                page.get_by_role('button', name='Lưu cài đặt', exact=True).click()
                expect(nav.get_by_role('button', name='Hỏi đáp', exact=True)).to_be_disabled()
            assert not errors, errors
            browser.close()
        print(f'{provider} Settings and all five tabs verified in Chrome.')
    finally:
        server.should_exit = True
        thread.join(10)
        fixture.tearDown()


if __name__ == '__main__':
    check_provider('openrouter')
    check_provider('cloudflare')
    check_provider('groq')
    check_provider('ollama')
