"""Parallel reading, realtime order, scroll and saved settings; no provider calls."""
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_web_api import WebApiTests
from caption.settings import Settings
from caption.translation import Config
from web_api.server import create_app


def main():
    fixture = WebApiTests(); fixture.setUp()
    settings = Settings.load()
    settings.translation_engine = 'chrome'
    settings.translation_partial = True
    settings.save()
    store = fixture.service.translations
    config = Config.from_settings(settings)
    def line(index, text):
        return store.line(fixture.cid, f'reading:{index}', 'now', text)
    first, second = line(1, 'First source sentence.'), line(2, 'Second source sentence.')
    a, b = store.begin(first, config), store.begin(second, config)
    store.finish(b, 'done', 'Second translated sentence.')
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline: raise AssertionError('Server did not start')
        time.sleep(.05)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            errors = []; page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            page.locator('nav button').nth(4).click()
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            page.get_by_role('button', name='Đọc song song', exact=True).click()
            page.keyboard.press('Escape')
            left, right = page.get_by_label('Đoạn nguyên văn', exact=True), page.get_by_label('Đoạn bản dịch', exact=True)
            live = page.get_by_label('Đoạn dịch trực tiếp', exact=True)
            header = page.locator('.translation-reading-head')
            controls = [
                header.get_by_role('combobox', name='Ngôn ngữ nguồn', exact=True),
                header.get_by_role('combobox', name='Ngôn ngữ đích', exact=True),
                header.get_by_role('button', name='Dừng'),
                header.get_by_role('button', name='Dịch các câu còn thiếu'),
            ]

            def expect_translation_colors(theme):
                page.evaluate('theme => { document.documentElement.dataset.theme = theme; }', theme)
                for control in controls[:-1]:
                    expect(control).to_have_css('background-color', 'rgb(20, 92, 70)')
                expect(controls[-1]).to_have_css('background-color', 'rgb(25, 116, 84)')
                for control in controls:
                    expect(control).to_have_css('color', 'rgb(255, 255, 255)')

            expect_translation_colors('light')
            expect_translation_colors('dark')
            expect(live).to_be_visible()
            expect(page.locator('.translation-reading-head header')).to_have_count(3)
            expect(left.locator('p')).to_have_text('First source sentence. Second source sentence.')
            expect(right.locator('p')).to_have_text('Second translated sentence.')
            untranslated = left.locator(f'[data-line-id="{first["id"]}"]')
            expect(untranslated).not_to_have_attribute('tabindex', '0')
            untranslated.hover()
            expect(page.locator('.translation-reading .is-highlighted')).to_have_count(0)
            right.locator(f'[data-line-id="{second["id"]}"]').hover()
            expect(left.locator('.is-highlighted')).to_have_count(1)
            expect(left.locator('.is-highlighted')).to_have_attribute('data-line-id', str(second['id']))
            untranslated.hover()
            expect(page.locator('.translation-reading .is-highlighted')).to_have_count(0)
            store.finish(a, 'done', 'First translated sentence.')
            expect(right.locator('p')).to_have_text('First translated sentence. Second translated sentence.')
            expect(untranslated).to_have_attribute('tabindex', '0')
            batch = [line(3, 'Third.'), line(4, 'Fourth.')]
            for attempt in store.begin_batch(batch, config):
                store.finish(attempt, 'done', 'One translated batch.')
            expect(right.locator('p')).to_have_text('First translated sentence. Second translated sentence. One translated batch.')
            shared_scroll = page.get_by_label('Cuộn nguyên văn và bản dịch', exact=True)
            expect(page.locator('.translation-reading .scroll')).to_have_count(1)
            source_first = left.locator(f'[data-line-id="{first["id"]}"]')
            target_first = right.locator(f'[data-line-id="{first["id"]}"]')
            page.locator('nav button').nth(4).hover()
            source_first.hover()
            expect(target_first).to_have_class('translation-sentence is-highlighted')
            expect(right.locator('.is-highlighted')).to_have_count(1)
            right.locator(f'[data-line-id="{second["id"]}"]').hover()
            expect(left.locator(f'[data-line-id="{second["id"]}"]')).to_have_class('translation-sentence is-highlighted')
            expect(source_first).to_have_class('translation-sentence')
            left.locator(f'[data-line-id="{batch[1]["id"]}"]').hover()
            expect(right.locator(f'[data-line-id="{batch[0]["id"]}"]')).to_have_class('translation-sentence is-highlighted')
            right.locator(f'[data-line-id="{batch[0]["id"]}"]').hover()
            expect(left.locator('.is-highlighted')).to_have_count(2)
            page.locator('nav button').nth(4).hover()
            expect(page.locator('.translation-reading .is-highlighted')).to_have_count(0)
            target_first.focus()
            expect(source_first).to_have_class('translation-sentence is-highlighted')
            target_first.evaluate('e => e.blur()')
            for i in range(5, 80):
                item = line(i, f'Source sentence {i} with enough text to test scrolling.')
                store.finish(store.begin(item, config), 'done', f'Translated sentence {i} with enough text to test scrolling.')
            expect(left).to_contain_text('Source sentence 79')
            page.wait_for_function("(() => { const e = document.querySelector('.translation-reading-scroll'); return e.scrollHeight - e.clientHeight - e.scrollTop < 3; })()")
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            page.get_by_role('checkbox', name='Tự cuộn xuống cuối', exact=True).uncheck()
            page.keyboard.press('Escape')
            shared_scroll.evaluate('e => e.scrollTop = 0')
            actions = page.locator('.translation-actions')
            controls_before_scroll = actions.bounding_box()
            before = [left.bounding_box()['y'], right.bounding_box()['y']]
            shared_scroll.evaluate('e => e.scrollTop = 50')
            after = [left.bounding_box()['y'], right.bounding_box()['y']]
            assert all(abs(start - end - 50) < 2 for start, end in zip(before, after))
            assert actions.bounding_box() == controls_before_scroll
            tail = line(80, 'Realtime tail.')
            store.finish(store.begin(tail, config), 'done', 'Realtime translation.')
            expect(right).to_contain_text('Realtime translation.')
            assert abs(shared_scroll.evaluate('e => e.scrollTop') - 50) < 2
            assert left.evaluate('e => e.scrollTop') == right.evaluate('e => e.scrollTop') == 0
            with fixture.service.lock:
                fixture.service.capture.update(active=True, conversation_id=fixture.cid, partial='Still speaking')
                fixture.service.translation_preview = 'Temporary translation'
            store.save_realtime(fixture.cid, 'live-1', config, 'Still speaking', 'Temporary translation')
            expect(live).to_contain_text('Temporary translation')
            expect(right).not_to_contain_text('Temporary translation')
            store.save_realtime(fixture.cid, 'live-2', config, 'More speech', 'Another live passage')
            expect(live.locator('p')).to_have_text('Temporary translation Another live passage')
            with fixture.service.lock:
                fixture.service.capture.update(active=False, partial='')
                fixture.service.translation_preview = ''
            expect(live.locator('p')).to_have_text('Temporary translation Another live passage')
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            live_toggle = page.get_by_role('checkbox', name='Dịch ngay khi đang nói', exact=True)
            live_toggle.click()
            expect(live_toggle).not_to_be_checked()
            expect(live).to_have_count(0)
            expect(page.locator('.translation-reading-head header')).to_have_count(2)
            live_toggle.click()
            expect(live_toggle).to_be_checked()
            expect(live.locator('p')).to_have_text('Temporary translation Another live passage')
            saved = Settings.load()
            assert saved.translation_view == 'parallel' and not saved.translation_auto_scroll
            assert saved.translation_partial and saved.translation_engine == 'chrome'
            page.reload(); page.locator('nav button').nth(4).click()
            expect(left).to_be_visible()
            expect(live.locator('p')).to_have_text('Temporary translation Another live passage')
            bottoms = [panel.locator('p').bounding_box()['y'] + panel.locator('p').bounding_box()['height'] for panel in (left, live, right)]
            assert max(bottoms) - min(bottoms) < 2, bottoms
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            expect(page.get_by_role('checkbox', name='Tự cuộn xuống cuối', exact=True)).not_to_be_checked()
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            page.screenshot(path='cache/translation-reading-dark.png')
            page.set_viewport_size({'width': 760, 'height': 900})
            expect(left).to_be_visible(); expect(right).to_be_visible()
            assert left.bounding_box()['x'] < live.bounding_box()['x'] < right.bounding_box()['x']
            page.keyboard.press('Escape')
            page.set_viewport_size({'width': 390, 'height': 900})
            shared_scroll.evaluate('e => e.scrollTop = 0')
            expect(page.get_by_role('combobox', name='Ngôn ngữ nguồn')).to_be_visible()
            expect(page.get_by_role('combobox', name='Ngôn ngữ đích')).to_be_visible()
            expect(actions.get_by_role('button', name='Dừng')).to_be_visible()
            box = actions.bounding_box()
            assert box['x'] + box['width'] <= 390
            assert left.locator('p[lang]').bounding_box()['y'] >= box['y'] + box['height']
            page.set_viewport_size({'width': 760, 'height': 900})
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            page.get_by_role('button', name='Theo từng câu', exact=True).click()
            expect(page.locator('.translation-grid')).to_be_visible()
            # Google tab sync always shows the full paragraph, even when the
            # saved view was per-line history; output mirrors Google's revisions.
            google = Settings.load()
            google.translation_engine = 'google_web'
            google.translation_view = 'history'
            google.save()
            google_config = Config.from_settings(google)
            source_text = '\n'.join(item['source_text'] for item in store.lines(fixture.cid))
            key = 'google-sync:' + google_config.fingerprint
            store.append_google(fixture.cid, google_config, source_text, 'First synchronized paragraph.')
            page.reload(); page.locator('nav button').nth(4).click()
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            expect(page.get_by_role('button', name='Theo từng câu', exact=True)).to_have_count(0)
            expect(right.locator('p[lang]')).to_have_text('First synchronized paragraph.')
            page.keyboard.press('Escape')
            translate_path = f'**/api/conversations/{fixture.cid}/translate'
            page.route(translate_path, lambda route: route.fulfill(json={'ok': True}))
            with page.expect_request(translate_path) as request:
                page.get_by_role('button', name='Đồng bộ bản dịch', exact=True).click()
            assert request.value.post_data_json == {'force': True}
            page.unroute(translate_path)
            store.append_google(fixture.cid, google_config, source_text, 'Rephrased synchronized paragraph. Added translation.')
            fixture.service.worker.on_google_update(fixture.cid, google_config)
            expect(right.locator('p[lang]')).to_have_text('Rephrased synchronized paragraph. Added translation.')
            expect(right.locator('[data-line-id]')).to_have_count(1)
            page.reload(); page.locator('nav button').nth(4).click()
            expect(right.locator('p[lang]')).to_have_text('Rephrased synchronized paragraph. Added translation.')
            page.get_by_role('button', name='Cài đặt Bản dịch', exact=True).click()
            page.get_by_role('button', name='Cài đặt phương thức dịch', exact=True).click()
            expect(page.get_by_role('spinbutton', name='Số câu mỗi nhóm', exact=True)).to_have_count(0)
            page.get_by_label('Phương thức dịch', exact=True).select_option('ollama')
            page.get_by_label('URL máy chủ Ollama LAN', exact=True).fill('http://192.168.1.10:11434')
            prompt = 'Dịch từ {source} sang {target}. Chỉ trả bản dịch.'
            page.get_by_label('Mẫu lệnh dịch Ollama', exact=True).fill(prompt)
            modal = page.locator('.modal-backdrop')
            expect(modal.get_by_role('checkbox', name='Dịch ngay khi đang nói')).to_be_checked()
            modal.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            expect(modal).to_have_count(0)
            saved = Settings.load()
            assert saved.translation_engine == 'ollama' and saved.translation_partial
            assert saved.translation_ollama_prompt == prompt
            expect(page.get_by_role('checkbox', name='Dịch ngay khi đang nói')).to_be_checked()
            assert not errors, errors
            browser.close()
            print('Parallel reading: realtime source order, batches, live preview, scroll on/off, saved settings/reload, dark/narrow layout passed.')
    finally:
        server.should_exit = True; thread.join(10); fixture.tearDown()


if __name__ == '__main__':
    main()
