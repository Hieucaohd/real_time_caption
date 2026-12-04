"""Settings UI against real API/SQLite with Windows controls replaced by a fake."""
from contextlib import contextmanager
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_web_api import WebApiTests
from test_livecaptions_settings import FakeControls
from caption import livecaptions_settings as captions
from caption.settings import Settings
from web_api.server import create_app


def main():
    fixture = WebApiTests(); fixture.setUp()
    profile = Settings.load()
    profile.web_capture_source = 'windows'
    profile.save()
    controls = FakeControls()
    @contextmanager
    def connected(_, **kwargs):
        yield controls
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline: raise RuntimeError('Server did not start')
        time.sleep(.05)
    try:
        with patch.object(captions, 'windows_controls', connected), sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1400, 'height': 1000})
            errors = []; page.on('pageerror', lambda e: errors.append(str(e)))
            page.route('**/api/chrome-tabs', lambda route: route.fulfill(json=[]))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            page.get_by_role('button', name='Cài đặt', exact=True).click()
            panel = page.get_by_role('region', name='Cài đặt Windows Live Captions')
            expect(panel.get_by_role('button', name='Lưu và áp dụng cho Windows')).to_be_enabled()
            assert controls.mic_calls == 0  # Opening settings does not manipulate Windows.
            language = panel.get_by_role('combobox', name='Ngôn ngữ Windows Live Captions')
            expect(panel.get_by_role('button', name='Tải lại ngôn ngữ và trạng thái từ Windows')).to_have_count(0)
            release = threading.Event()
            read_windows = captions.read_windows
            def delayed_read(store):
                release.wait(5)
                return read_windows(store)
            with patch.object(captions, 'read_windows', side_effect=delayed_read) as read:
                language.click()
                try:
                    expect(language).to_have_attribute('aria-busy', 'true')
                    expect(panel.get_by_role('status')).to_contain_text('Đang tải ngôn ngữ')
                finally:
                    release.set()
                panel.get_by_role('option', name='Japanese (Japan)', exact=True).click()
                assert read.call_count == 1
            expect(panel.get_by_role('checkbox')).to_be_checked()
            panel.get_by_role('checkbox').uncheck()
            panel.get_by_role('button', name='Lưu và áp dụng cho Windows').click()
            expect(panel.get_by_role('status')).to_contain_text('Đã lưu và xác nhận')
            assert fixture.service.store.livecaptions_preferences() == {'microphone': False, 'language': 'Japanese (Japan)'}
            assert controls.language == 'Japanese (Japan)' and not controls.mic
            page.reload()
            page.get_by_role('button', name='Cài đặt', exact=True).click()
            expect(language).to_contain_text('Japanese (Japan)')
            expect(panel.get_by_role('checkbox')).not_to_be_checked()
            previous_reads = controls.language_reads
            language.focus(); language.press('ArrowDown')
            expect(panel.get_by_role('option', name='Japanese (Japan)', exact=True)).to_be_focused()
            assert controls.language_reads == previous_reads + 1
            page.keyboard.press('Escape')
            expect(language).to_have_attribute('aria-expanded', 'false')
            # Failed automation keeps a readable error and leaves persisted preferences intact.
            panel.get_by_role('checkbox').check()
            with patch.object(captions, 'apply_windows', side_effect=captions.CaptionsSettingsError('Windows chưa sẵn sàng')):
                panel.get_by_role('button', name='Lưu và áp dụng cho Windows').click()
                expect(panel.get_by_role('alert')).to_contain_text('Windows chưa sẵn sàng')
                expect(panel.get_by_role('alert')).to_contain_text('không dừng việc đọc phụ đề')
            assert fixture.service.store.livecaptions_preferences()['microphone'] is False
            controls.ready = False
            panel.get_by_role('button', name='Lưu và áp dụng cho Windows').click()
            expect(panel.get_by_role('status')).to_contain_text('tải gói ngôn ngữ')
            expect(panel.get_by_role('status')).not_to_contain_text('xác nhận')
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            page.screenshot(path='cache/livecaptions-settings-dark.png')
            assert not errors, errors
            page.get_by_role('button', name='Đóng cài đặt', exact=True).click()
            page.get_by_role('button', name='Cuộc hội thoại mới', exact=True).click()
            naming = page.get_by_role('dialog', name='Tạo cuộc hội thoại mới', exact=True)
            title_input = naming.get_by_label('Tên cuộc hội thoại', exact=True)
            title_input.fill('   ')
            expect(naming.get_by_role('button', name='Tạo cuộc hội thoại', exact=True)).to_be_disabled()
            title_input.fill('After Windows settings')
            page.route('**/api/conversations', lambda route: route.fulfill(status=400, json={'detail': 'Temporary save failure'})
                       if route.request.method == 'POST' else route.continue_())
            naming.get_by_role('button', name='Tạo cuộc hội thoại', exact=True).click()
            expect(naming.get_by_role('alert')).to_contain_text('Temporary save failure')
            expect(title_input).to_have_value('After Windows settings')
            page.unroute('**/api/conversations')
            title_input.press('Enter')
            expect(naming).to_have_count(0)
            assert len([c for c in fixture.service.store.list() if c.title == 'After Windows settings']) == 1
            page.get_by_role('button', name='Cuộc hội thoại mới', exact=True).click()
            naming.get_by_label('Tên cuộc hội thoại', exact=True).press('Escape')
            expect(naming).to_have_count(0)
            # A settings notice belongs in Settings; it is not a capture failure.
            fixture.service.capture['warning'] = 'Settings verification unavailable'
            page.reload()
            expect(page.get_by_role('alert')).to_have_count(0)
            # Actual errors remain visible, can be dismissed across polling, and
            # a different error is shown again instead of being permanently hidden.
            fixture.service.capture['error'] = 'First capture error'
            expect(page.get_by_role('alert')).to_contain_text('First capture error')
            page.get_by_role('button', name='Đóng lỗi').click()
            page.wait_for_timeout(1500)
            expect(page.get_by_role('alert')).to_have_count(0)
            fixture.service.capture['error'] = 'Second capture error'
            expect(page.get_by_role('alert')).to_contain_text('Second capture error')
            browser.close()
            print('Live Captions settings UI: scan, apply, SQLite reload, errors and setup-required state passed.')
    finally:
        server.should_exit = True; thread.join(timeout=10); fixture.tearDown()


if __name__ == '__main__':
    main()
