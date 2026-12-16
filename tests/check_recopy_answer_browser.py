"""Chat/node recopy controls against the real API and SQLite, with a fake provider."""
from workspace_navigation import tab_button
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_recopy_answer import RecopyApiTests, RESULT
from caption.settings import Settings
from web_api.server import create_app


def main():
    fixture = RecopyApiTests(); fixture.setUp()
    settings = Settings.load()
    settings.web_language = 'vi'
    settings.chatgpt_selected_tab = 'saved'
    settings.save()
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline: raise AssertionError('Server did not start')
        time.sleep(.05)
    release = threading.Event()
    def copy(*args):
        release.wait(5)
        return RESULT
    try:
        with patch('web_api.recopy.recopy_response', side_effect=copy) as copied, patch('caption.chatgpt.ask') as ask, sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1500, 'height': 1000})
            page.add_init_script('''
                Object.defineProperty(navigator, 'clipboard', {
                    value: {writeText: async () => { throw new Error('Clipboard API denied'); }}
                });
                document.execCommand = command => {
                    if (command !== 'copy' || !(document.activeElement instanceof HTMLTextAreaElement)) return false;
                    window.copiedText = document.activeElement.value;
                    return true;
                };
            ''')

            def assert_copied(button, expected):
                page.evaluate('window.copiedText = null')
                button.click()
                page.wait_for_function('expected => window.copiedText === expected', arg=expected)

            errors = []; page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            tab_button(page, 'Hỏi đáp').click()
            page.get_by_role('button', name='Lấy lại câu trả lời', exact=True).click()
            try:
                expect(page.get_by_role('button', name='Đang lấy lại…', exact=True)).to_be_disabled()
                expect(page.locator('.message.bot')).to_contain_text('Original answer')
            finally:
                release.set()
            expect(page.locator('.message.bot')).to_contain_text('Actual answer')
            expect(page.locator('.recopy-answer [role=status]')).to_contain_text('Đã lấy lại và lưu')
            assert_copied(page.locator('.message.bot').get_by_role('button', name='Sao chép', exact=True), RESULT['content'])
            copied.assert_called_once()
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            page.locator(f'[data-node-id="{fixture.child["id"]}"]').click()
            expect(page.locator('.research-question h3')).to_have_text('Explain')
            page.get_by_role('button', name='Lấy lại câu trả lời', exact=True).click()
            expect(page.locator('.research-answer')).to_contain_text('Actual answer')
            expect(page.locator('.research-node-actions .research-status')).to_have_count(0)
            expect(page.locator('.research-understood input')).to_be_enabled()
            assert_copied(page.locator('.research-reader-actions').get_by_role('button', name='Sao chép', exact=True), RESULT['content'])
            assert copied.call_count == 2
            ask.assert_not_called()
            page.reload()
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            expect(page.locator('.research-answer')).to_contain_text('Actual answer')
            copied.side_effect = lambda *args: {**RESULT, 'content': ''}
            page.get_by_role('button', name='Lấy lại câu trả lời', exact=True).click()
            error = page.locator('.research-reader-actions .recopy-answer [role=alert]')
            expect(error).to_be_visible()
            expect(error).to_contain_text('vẫn rỗng')
            expect(page.locator('.research-answer')).to_contain_text('Actual answer')
            fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'Missing saved source')
            fixture.service.store.add_message(fixture.cid, 'bot', 'Ollama LAN · local', 'API answer')
            tab_button(page, 'Hỏi đáp').click()
            answer = page.locator('.message.bot').filter(has_text='Actual answer')
            open_button = answer.get_by_role('button', name='Mở trên ChatGPT', exact=True)
            with patch('caption.chatgpt_navigation.open_response', return_value={'response_position': 2}) as opened:
                expect(open_button).to_be_enabled()
                with page.expect_response(lambda response: response.url.endswith('/open-chatgpt')) as result:
                    open_button.click()
                assert result.value.ok
                opened.assert_called_once_with(RESULT['response_conversation_url'], 2)
            expect(page.locator('.message.bot').filter(has_text='Missing saved source').get_by_role('button', name='Mở trên ChatGPT', exact=True)).to_be_disabled()
            expect(page.locator('.message.bot').filter(has_text='API answer').get_by_role('button', name='Mở trên ChatGPT', exact=True)).to_have_count(0)
            fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', '## Summary with $x^2$', kind='summary')
            tab_button(page, 'Tóm tắt').click()
            assert_copied(page.locator('.answer-actions').get_by_role('button', name='Sao chép', exact=True), '## Summary with $x^2$')
            event = fixture.service.realtime_chat.store.create(fixture.cid, 'chat', 'Realtime question')
            fixture.service.realtime_chat.store.update(event, 'done', '**Realtime answer** $y^2$')
            tab_button(page, 'Hỏi đáp trực tiếp').click()
            assert_copied(page.locator('.rt-chat-column .answer-actions').get_by_role('button', name='Sao chép', exact=True), '**Realtime answer** $y^2$')
            assert not errors, errors
            browser.close()
            print('Chat and research recopy, saved answer navigation, and provider-specific controls passed.')
    finally:
        release.set(); server.should_exit = True; thread.join(10); fixture.tearDown()


if __name__ == '__main__':
    main()
