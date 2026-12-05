"""Exercise both web languages with an isolated backend and no provider calls."""
from workspace_navigation import open_tab_menu, tab_button, toggle_tab_settings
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
        older_summary = fixture.service.store.add_message(fixture.cid, 'bot', 'Summary', 'An earlier summary.', kind='summary')
        latest_summary = fixture.service.store.add_message(
            fixture.cid, 'bot', 'Summary',
            '\n\n'.join(f'Latest summary paragraph {index}.' for index in range(1, 36)),
            kind='summary',
        )
        transcript = fixture.service.transcript_for(fixture.cid)
        for index in range(45):
            transcript.write(f'Transcript line {index}.', end_of_utterance=True)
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
                context.add_init_script("""Object.defineProperty(navigator.clipboard, 'writeText', {
                    value: async text => { window.copiedTranscript = text; },
                });""")
                page = context.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base)
                vi_tabs = ['Hỏi đáp trực tiếp', 'Bản dịch', 'Tóm tắt', 'Hỏi đáp',
                           'Nghiên cứu theo nhánh', 'Bản ghi', 'Từ vựng']
                en_tabs = ['Realtime chat', 'Translation', 'Summary', 'Chat',
                           'Branch research', 'Transcript', 'Vocabulary']
                expect(page.locator('.workspace-current-tab')).to_have_text('Hỏi đáp trực tiếp')
                expect(page.locator('.realtime-chat').get_by_role('button', name='Bắt đầu', exact=True)).to_be_visible()

                def verify_transcript(language):
                    is_english = language == 'en'
                    actions_label = 'Transcript actions' if is_english else 'Thao tác bản ghi'
                    tab_button(page, 'Transcript' if is_english else 'Bản ghi').click()
                    viewport = page.locator('.transcript.scroll')
                    content = viewport.locator('pre')
                    actions = page.get_by_role('group', name=actions_label, exact=True)
                    copy_button = actions.get_by_role('button', name='Copy' if is_english else 'Sao chép', exact=True)
                    clear_button = actions.get_by_role('button', name='Clear view' if is_english else 'Ẩn nội dung', exact=True)
                    download_link = actions.get_by_role('link', name='Download' if is_english else 'Tải xuống', exact=True)
                    expect(content).to_contain_text('Transcript line 44.')
                    for control in (copy_button, clear_button, download_link):
                        expect(control).to_be_visible()
                    expect(page.locator('.workspace .panel-toolbar')).to_have_count(0)
                    scroll_box = viewport.bounding_box()
                    actions_box = actions.bounding_box()
                    assert scroll_box['y'] == page.locator('.workspace').bounding_box()['y']
                    assert scroll_box['y'] <= actions_box['y'] < scroll_box['y'] + 16
                    assert actions_box['x'] + actions_box['width'] <= scroll_box['x'] + scroll_box['width']
                    viewport.evaluate('el => { el.scrollTop = 0; }')
                    assert actions.bounding_box() == actions_box
                    if not is_english:
                        return

                    copy_button.click()
                    assert 'Transcript line 44.' in page.evaluate('window.copiedTranscript')
                    clear_button.click()
                    expect(content).to_be_hidden()
                    actions.get_by_role('button', name='Show again', exact=True).click()
                    expect(content).to_contain_text('Transcript line 44.')
                    toggle_tab_settings(page, 'Transcript settings')
                    page.get_by_role('spinbutton', name='Lines to download (0 = all)').fill('2')
                    page.keyboard.press('Escape')
                    with page.expect_download() as download:
                        download_link.click()
                    exported = download.value.path().read_text(encoding='utf-8')
                    assert 'Transcript line 43.' in exported and 'Transcript line 44.' in exported
                    assert 'Transcript line 42.' not in exported
                    page.set_viewport_size({'width': 390, 'height': 720})
                    for control in (copy_button, clear_button, download_link):
                        expect(control).to_be_visible()
                        expect(control.locator('span')).to_be_hidden()
                    box = actions.bounding_box()
                    assert 0 <= box['x'] and box['x'] + box['width'] <= 390
                    page.set_viewport_size({'width': 1440, 'height': 1000})

                def verify_summary(language):
                    is_english = language == 'en'
                    tab_button(page, 'Summary' if is_english else 'Tóm tắt').click()
                    viewport = page.locator('.summary.scroll')
                    history = page.get_by_role('combobox', name='Summary history' if is_english else 'Lịch sử tóm tắt')
                    summarize = page.get_by_role('button', name='Summarize' if is_english else 'Tạo bản tóm tắt')
                    prompt = page.get_by_role('combobox', name='Summary prompt' if is_english else 'Mẫu lệnh tóm tắt')
                    expect(history).to_have_value(str(latest_summary))
                    expect(summarize).to_be_visible()
                    expect(prompt).to_be_enabled()
                    expect(viewport).to_contain_text('Latest summary paragraph 35.')
                    expect(page.locator('.workspace .panel-toolbar')).to_have_count(0)
                    scroll_box = viewport.bounding_box()
                    history_box, button_box = history.bounding_box(), summarize.bounding_box()
                    prompt_box = prompt.bounding_box()
                    assert scroll_box['y'] == page.locator('.workspace').bounding_box()['y']
                    assert scroll_box['y'] <= history_box['y'] < scroll_box['y'] + 16
                    assert history_box['y'] == button_box['y']
                    assert prompt_box['y'] >= button_box['y'] + button_box['height']
                    assert prompt_box['x'] + prompt_box['width'] == button_box['x'] + button_box['width']
                    assert history_box['x'] - scroll_box['x'] <= 16
                    assert scroll_box['x'] + scroll_box['width'] - button_box['x'] - button_box['width'] <= 16
                    assert viewport.evaluate('el => { el.scrollTop = el.scrollHeight; return el.scrollTop; }') > 0
                    assert history.bounding_box() == history_box and summarize.bounding_box() == button_box
                    assert prompt.bounding_box() == prompt_box
                    history.select_option(str(older_summary))
                    expect(viewport).to_contain_text('An earlier summary.')
                    history.select_option(str(latest_summary))
                    expect(viewport).to_contain_text('Latest summary paragraph 35.')
                    if is_english:
                        page.set_viewport_size({'width': 390, 'height': 720})
                        expect(history).to_be_visible()
                        expect(summarize).to_be_visible()
                        expect(prompt).to_be_visible()
                        expect(summarize.locator('span')).to_be_hidden()
                        assert history.bounding_box()['x'] + history.bounding_box()['width'] < summarize.bounding_box()['x']
                        viewport.evaluate('el => { el.scrollTop = 0; }')
                        prompt_box = prompt.bounding_box()
                        assert viewport.locator('.response-markdown').bounding_box()['y'] >= prompt_box['y'] + prompt_box['height']
                        page.set_viewport_size({'width': 1440, 'height': 1000})

                def verify_tabs(language, tabs, first, last, save_settings, send):
                    expect(page.locator('html')).to_have_attribute('lang', language)
                    expect(open_tab_menu(page).locator('[data-workspace-tab]')).to_have_text(tabs)
                    for label in tabs:
                        tab_button(page, label).click()
                        gear = first.format(label)
                        toggle_tab_settings(page, gear)
                        expect(page.get_by_role('dialog', name=gear, exact=True)).to_be_visible()
                        page.keyboard.press('Escape')
                        bell = last
                        page.get_by_role('button', name=bell, exact=True).click()
                        expect(page.get_by_role('dialog', name=bell, exact=True)).to_be_visible()
                        page.keyboard.press('Escape')
                    chat = 'Chat' if language == 'en' else 'Hỏi đáp'
                    tab_button(page, chat).click()
                    expect(page.get_by_role('button', name=send, exact=True)).to_be_visible()
                    expect(page.locator('.message.bot')).to_contain_text('A saved answer.')
                    toggle_tab_settings(page, first.format(chat))
                    expect(page.get_by_role('button', name=save_settings, exact=True)).to_be_visible()
                    page.keyboard.press('Escape')

                verify_tabs('vi', vi_tabs, 'Cài đặt {}', 'Thông báo', 'Lưu cài đặt hỏi đáp', 'Gửi')
                verify_transcript('vi')
                verify_summary('vi')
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
                verify_tabs('en', en_tabs, '{} settings', 'Notifications', 'Save chat settings', 'Send')
                verify_transcript('en')
                verify_summary('en')
                expect(page).to_have_title('Real-time Caption')
                assert Settings.load().web_language == 'en'
                assert fixture.client.patch('/api/settings', json={'web_language': 'invalid'},
                                            headers=fixture.headers).status_code == 422

                popup = context.new_page()
                popup.goto(f'{base}/?realtime_popup={fixture.cid}')
                popup.get_by_role('button', name='Popup display', exact=True).click()
                expect(popup.get_by_label('Popup font size')).to_be_visible()
                other_context = browser.new_context()
                reopened = other_context.new_page()
                reopened.goto(base)
                expect(reopened.locator('.workspace-current-tab')).to_have_text('Realtime chat')
                expect(open_tab_menu(reopened).locator('[data-workspace-tab]')).to_have_text(en_tabs)
                page.get_by_role('button', name='Settings', exact=True).click()
                page.get_by_role('combobox', name='Interface language').select_option('vi')
                page.get_by_role('button', name='Save settings', exact=True).click()
                expect(open_tab_menu(page).locator('[data-workspace-tab]')).to_have_text(vi_tabs)
                expect(popup.get_by_label('Cỡ chữ cửa sổ nổi')).to_be_visible()
                expect(open_tab_menu(reopened).locator('[data-workspace-tab]')).to_have_text(vi_tabs)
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
