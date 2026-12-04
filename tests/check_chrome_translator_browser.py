"""Real Settings, CDP adapter and worker/SQLite; fake only the browser AI model."""
from pathlib import Path
import socket
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_web_api import WebApiTests
from caption import chrome_translate
from caption.settings import Settings
from caption.transcriber import Event
from web_api.server import create_app

FAKE_API = """(() => {
  window.modelCreates = 0;
  window.Translator = {
    availability: async ({sourceLanguage}) => sourceLanguage === 'ko' ? 'unavailable' : 'downloadable',
    create: async (options) => {
      window.modelCreates++;
      options.monitor({addEventListener(type, listener) { listener({loaded: .5}); }});
      await new Promise(resolve => setTimeout(resolve, 100));
      return {translate: async (text, {signal}) => {
        if (signal.aborted) throw new DOMException('aborted', 'AbortError');
        if (window.holdTranslations) return new Promise((resolve, reject) => {
          window.pendingTranslations ??= {};
          window.pendingTranslations[text] = () => resolve('Bản dịch: ' + text);
          signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        });
        return 'Bản dịch: ' + text;
      }};
    }
  };
})();"""


def main():
    fixture = WebApiTests(); fixture.setUp()
    settings = Settings.load()
    settings.web_capture_source = 'windows'
    settings.translation_enabled = settings.translation_partial = False
    settings.translation_view = 'history'
    settings.save()
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline: raise RuntimeError('Server did not start')
        time.sleep(.05)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); cdp_port = sock.getsockname()[1]
    try:
        with sync_playwright() as p, patch.object(chrome_translate, 'CDP_URL', f'http://127.0.0.1:{cdp_port}'):
            browser = p.chromium.launch(channel='chrome', headless=True, args=[f'--remote-debugging-port={cdp_port}'])
            page = browser.new_page(viewport={'width': 1400, 'height': 1100})
            page.add_init_script(FAKE_API)
            errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            page.get_by_role('button', name='Cài đặt', exact=True).click()
            page.get_by_role('combobox', name='Phương thức dịch', exact=True).select_option('chrome')
            expect(page.get_by_role('combobox', name='Ngôn ngữ nguồn', exact=True)).to_have_count(0)
            expect(page.get_by_role('combobox', name='Ngôn ngữ đích', exact=True)).to_have_count(0)
            page.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            expect(page.locator('.modal')).to_have_count(0)
            page.get_by_role('button', name='Bản dịch', exact=True).click()
            language = page.get_by_role('combobox', name='Ngôn ngữ nguồn', exact=True)
            target_language = page.get_by_role('combobox', name='Ngôn ngữ đích', exact=True)
            expect(language).to_be_enabled()
            original_pair = fixture.service.translations.language_pair(fixture.cid)
            target_language.select_option(language.input_value())
            expect(page.get_by_text('Chọn hai ngôn ngữ khác nhau.', exact=True)).to_be_visible()
            expect(page.get_by_role('button', name='Dịch các câu còn thiếu', exact=True)).to_be_disabled()
            assert fixture.service.translations.language_pair(fixture.cid) == original_pair
            target_language.select_option('vi')
            language.select_option('ko')
            expect(language).to_be_enabled()
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            panel = page.get_by_role('region', name='Chrome Translator API')
            expect(panel).to_be_visible()
            expect(panel.get_by_role('alert')).to_contain_text('chưa hỗ trợ cặp')
            page.keyboard.press('Escape')
            language.select_option('ja')
            expect(language).to_be_enabled()
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            panel.get_by_role('button', name='Tải / khởi tạo gói ngôn ngữ').click()
            expect(panel.get_by_role('status')).to_contain_text('Sẵn sàng dịch ja → vi')
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            expect(panel).not_to_be_visible()
            assert Settings.load().translation_engine == 'chrome'
            config = fixture.service.translation_config(fixture.cid)
            assert (config.source, config.target) == ('ja', 'vi')
            line = fixture.service.translations.line(fixture.cid, 'chrome:test', 'now', 'こんにちは')
            assert fixture.service.worker.submit(line, config)
            deadline = time.monotonic() + 15
            while True:
                history = fixture.service.translations.history(line['id'])
                if history and history[-1]['status'] not in ('queued', 'working'): break
                if time.monotonic() > deadline: raise AssertionError('Worker did not finish')
                page.wait_for_timeout(50)
            assert history[-1]['status'] == 'done', history
            assert history[-1]['translated_text'] == 'Bản dịch: こんにちは'
            assert history[-1]['engine'] == 'chrome'
            assert not fixture.service.worker.submit(line, config)  # Existing DB cache.
            assert page.evaluate('window.modelCreates') == 1
            page.locator('nav button').nth(4).click()
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            live_toggle = page.get_by_role('checkbox', name='Dịch ngay khi đang nói', exact=True)
            expect(live_toggle).to_be_visible()
            live_toggle.click()
            expect(live_toggle).to_be_checked()
            page.get_by_role('checkbox', name='Tự động dịch', exact=True).click()
            expect(page.get_by_role('checkbox', name='Tự động dịch', exact=True)).to_be_checked()
            page.keyboard.press('Escape')
            fixture.post(f'/api/conversations/{fixture.cid}/capture')
            fixture.service.on_caption(Event('partial', 'Unfinished speech'))
            fixture.service.on_caption(Event('partial', 'Unfinished speech with more words'))
            preview = page.get_by_label('Bản dịch tạm', exact=True)
            expect(preview).to_contain_text('Bản dịch: Unfinished speech with more words', timeout=15000)
            assert len(fixture.service.translations.lines(fixture.cid)) == 1  # No finalized caption emitted.
            fixture.post('/api/capture/pause')
            expect(preview).to_have_count(0)
            # Three independent requests reach the browser before any resolves.
            page.evaluate('window.holdTranslations = true')
            slow = fixture.service.translations.line(fixture.cid, 'parallel:slow', 'now', 'Slow final')
            fast = fixture.service.translations.line(fixture.cid, 'parallel:fast', 'now', 'Fast final')
            fixture.service.worker.submit(slow, config)
            fixture.service.worker.submit(fast, config)
            fixture.service.worker.preview(fixture.cid, 'Concurrent preview', config, 100)
            page.wait_for_function('Object.keys(window.pendingTranslations || {}).length === 3', timeout=15000)
            # All three CDP lanes must leave native user dialogs alone.
            dialogs = []
            page.once('dialog', lambda dialog: dialogs.append(dialog))
            page.evaluate("setTimeout(() => { window.dialogProbe = prompt('User-owned prompt'); }, 20)")
            page.wait_for_timeout(500)
            assert len(dialogs) == 1
            dialogs[0].accept('User choice')
            assert page.evaluate('window.dialogProbe') == 'User choice'
            # App naming is a DOM form and stays usable while translations run.
            page.get_by_role('button', name='Cuộc hội thoại mới', exact=True).click()
            naming = page.get_by_role('dialog', name='Tạo cuộc hội thoại mới', exact=True)
            naming.get_by_label('Tên cuộc hội thoại', exact=True).fill('Created during translation')
            naming.get_by_role('button', name='Tạo cuộc hội thoại', exact=True).click()
            expect(naming).to_have_count(0)
            assert any(c.title == 'Created during translation' for c in fixture.service.store.list())
            page.get_by_role('button', name='Tùy chọn Created during translation', exact=True).click()
            page.get_by_role('button', name='Đổi tên', exact=True).click()
            naming = page.get_by_role('dialog', name='Đổi tên cuộc hội thoại', exact=True)
            naming.get_by_label('Tên cuộc hội thoại', exact=True).fill('Renamed during translation')
            naming.get_by_role('button', name='Lưu tên', exact=True).click()
            expect(naming).to_have_count(0)
            assert any(c.title == 'Renamed during translation' for c in fixture.service.store.list())
            page.evaluate("window.pendingTranslations['Fast final']()")
            deadline = time.monotonic() + 5
            while fixture.service.translations.history(fast['id'])[-1]['status'] != 'done':
                if time.monotonic() > deadline: raise AssertionError('Fast result blocked behind slow request')
                page.wait_for_timeout(50)
            assert fixture.service.translations.history(slow['id'])[-1]['status'] == 'working'
            with page.expect_response('**/api/translation/stop'):
                page.get_by_role('button', name='Dừng', exact=True).click()
            deadline = time.monotonic() + 5
            while fixture.service.translations.history(slow['id'])[-1]['status'] != 'cancelled':
                if time.monotonic() > deadline: raise AssertionError('Stop did not cancel active request')
                page.wait_for_timeout(50)
            page.evaluate('window.holdTranslations = false')
            expect(language).to_have_value('ja')
            target_language.select_option('fr')
            expect(target_language).to_be_enabled()
            other = next(c for c in fixture.service.store.list() if c.title == 'Renamed during translation')
            assert fixture.service.translation_config(other.id).target == 'fr'
            page.locator('.conversation').filter(has_text='Shared lesson').click()
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            expect(language).to_have_value('ja')
            expect(target_language).to_have_value('vi')
            expect(panel.get_by_role('status')).to_contain_text('Sẵn sàng')
            page.get_by_role('button', name='Cài đặt phương thức dịch', exact=True).click()
            expect(page.locator('.modal').get_by_role('checkbox', name='Dịch ngay khi đang nói', exact=True)).to_be_checked()
            page.get_by_role('combobox', name='Phương thức dịch', exact=True).select_option('google_web')
            expect(page.locator('.modal').get_by_role('checkbox', name='Dịch ngay khi đang nói', exact=True)).to_have_count(0)
            page.get_by_role('button', name='Đóng cài đặt', exact=True).click()
            page.reload()
            page.get_by_role('button', name='Bản dịch', exact=True).click()
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            expect(page.get_by_role('combobox', name='Ngôn ngữ nguồn', exact=True)).to_have_value('ja')
            page.get_by_role('button', name='Cài đặt', exact=True).click()
            expect(page.get_by_role('combobox', name='Phương thức dịch', exact=True)).to_have_value('chrome')
            # Old document models are gone; a model requiring download must be
            # prepared explicitly, never silently redownloaded by a background job.
            page.evaluate("window.__rtcChromeTranslator.start({id:'cold',text:'hello',source:'ja',target:'vi'})")
            page.wait_for_function("window.__rtcChromeTranslator.read('cold')?.status === 'error'")
            assert page.evaluate("window.__rtcChromeTranslator.read('cold').code") == 'setup'
            assert page.evaluate('window.modelCreates') == 0
            # Replace the app tab while the persistent CDP workers are idle.
            # They must discover the new document, not keep stale cached pages.
            replacement = browser.new_page()
            replacement.add_init_script(FAKE_API)
            replacement.goto(page.url)
            replacement.wait_for_function('!!window.__rtcChromeTranslator')
            replacement.evaluate("window.__rtcChromeTranslator.prepare('ja', 'vi')")
            page.close()
            replacement_line = fixture.service.translations.line(fixture.cid, 'replacement', 'now', 'After replacing app tab')
            fixture.service.worker.submit(replacement_line, config)
            deadline = time.monotonic() + 15
            while fixture.service.translations.history(replacement_line['id'])[-1]['status'] in ('queued', 'working'):
                if time.monotonic() > deadline: raise AssertionError('Replacement tab was not detected')
                replacement.wait_for_timeout(50)
            assert fixture.service.translations.history(replacement_line['id'])[-1]['status'] == 'done'
            assert not errors, errors
            browser.close()
            print('Chrome Translator: Settings/save/reload, Chrome-only live preview before finalization, CDP worker, SQLite persistence/cache and no background downloads passed.')
    finally:
        server.should_exit = True; thread.join(timeout=10); fixture.tearDown()


if __name__ == '__main__':
    main()
