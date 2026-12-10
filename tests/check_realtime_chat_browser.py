"""Chrome integration smoke test using an isolated DB and mocked ChatGPT only."""
from workspace_navigation import tab_button, toggle_tab_settings
from io import BytesIO
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright, expect
from caption.settings import Settings
from test_realtime_chat import RealtimeChatTests, tab
from web_api.server import create_app


def main():
    fixture = RealtimeChatTests(); fixture.setUp()
    settings = Settings.load()
    settings.web_language = 'vi'
    settings.save()
    fixture.rt.store.save(fixture.cid, {**fixture.config, 'selected_tab':'', 'summary_tab':''})
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError('Test server did not start')
        time.sleep(.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        with patch('web_api.realtime_chat.chatgpt.open_new_chatgpt_tab', side_effect=[tab('actions-tab'), tab('summary-tab')]) as opened, sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1000})
            errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(f'http://127.0.0.1:{port}')
            panel = page.locator('.realtime-chat')
            expect(panel).to_be_visible()
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp trực tiếp')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mẫu lệnh', exact=True)).to_be_visible()
            for kind, label, text in [('actions', 'Gợi ý hành động', 'BROWSER ACTIONS: return "actions" JSON'),
                                      ('summary', 'Tóm tắt', 'BROWSER SUMMARY: summarize decisions')]:
                page.get_by_role('button', name='Sửa mẫu lệnh ' + label, exact=True).click()
                dialog = page.get_by_role('dialog', name='Sửa mẫu lệnh ' + label, exact=True)
                expect(dialog).to_be_visible()
                dialog.get_by_label('Tên mẫu lệnh trực tiếp', exact=True).fill('Meeting ' + kind)
                dialog.get_by_label('Nội dung mẫu lệnh trực tiếp', exact=True).fill(text)
                dialog.get_by_role('button', name='Lưu thành mẫu mới', exact=True).click()
                expect(dialog).to_have_count(0)
                expect(page.get_by_label('Mẫu lệnh ' + label, exact=True)).to_have_value('Meeting ' + kind)
            page.get_by_label('Chu kỳ hỏi đáp trực tiếp', exact=True).fill('5')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Gợi ý', exact=True)).to_have_value(str(fixture.config['power']))
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Trả lời', exact=True)).to_have_value(str(fixture.config['reply_power']))
            page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Gợi ý', exact=True).select_option('2')
            page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Trả lời', exact=True).select_option('-1')
            page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Tóm tắt', exact=True).select_option('0')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Tab ChatGPT', exact=True)).to_have_count(0)
            expect(page.get_by_label('Tab tóm tắt realtime', exact=True)).to_have_count(0)
            expect(page.get_by_label('Hỏi đáp trực tiếp · Số dòng bản ghi (0 = tất cả)', exact=True)).to_have_count(0)
            for label in ('Đính kèm bản ghi', 'Đính kèm lịch sử hỏi đáp', 'Cuộc hội thoại ChatGPT mới'):
                expect(page.get_by_label(label, exact=True)).to_have_count(0)
            follow_chat = page.get_by_label('Tự cuộn hỏi đáp', exact=True)
            follow_summary = page.get_by_label('Tự cuộn Tóm tắt', exact=True)
            follow_chat.uncheck()
            follow_summary.check()
            page.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            expect(panel.get_by_role('status')).to_contain_text('Đã lưu')
            page.keyboard.press('Escape')
            panel.get_by_role('button', name='Bắt đầu', exact=True).click()
            suggestions = panel.get_by_role('button', name='Gợi ý hành động', exact=True)
            explain = panel.get_by_role('button', name='Explain', exact=True)
            status_button = panel.get_by_role('button', name='Trạng thái Chat realtime', exact=True)
            status_panel = panel.get_by_role('region', name='Trạng thái Chat realtime', exact=True)
            floating = panel.locator('.rt-floating-bar')
            expect(panel.locator('.rt-toolbar, .rt-lane-status')).to_have_count(0)
            expect(status_panel).to_be_hidden()
            assert panel.locator('.rt-columns').bounding_box()['y'] == panel.locator('.rt-workspace').bounding_box()['y']
            expect(suggestions.locator('.rt-suggestions-count')).to_have_text('1', timeout=10000)
            expect(suggestions).to_have_attribute('aria-expanded', 'false')
            expect(explain).to_be_hidden()
            chat_history = panel.locator('.chat-scroll')
            collapsed_height = chat_history.bounding_box()['height']
            suggestions.hover()
            expect(explain).to_be_visible()
            assert chat_history.bounding_box()['height'] == collapsed_height
            chat_history.hover(position={'x': 500, 'y': 30})
            expect(explain).to_be_hidden()
            suggestions.press('Enter')
            expect(explain).to_be_visible()
            explain.press('Escape')
            expect(explain).to_be_hidden()
            expect(suggestions).to_be_focused()
            expect(panel.locator('.rt-summaries')).to_contain_text('Summary of new content')
            assert opened.call_count == 2
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp trực tiếp')
            advanced = page.locator('.llm-tab-settings')
            advanced.locator('summary').click()
            expect(advanced.get_by_label('Cách gửi câu hỏi', exact=True)).to_be_disabled()
            advanced.locator('summary').click()
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Gợi ý', exact=True)).to_be_disabled()
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Trả lời', exact=True)).to_be_disabled()
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Tóm tắt', exact=True)).to_be_disabled()
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mẫu lệnh', exact=True)).to_be_disabled()
            for label in ('Gợi ý hành động', 'Tóm tắt'):
                expect(page.get_by_label('Mẫu lệnh ' + label, exact=True)).to_be_disabled()
                expect(page.get_by_role('button', name='Sửa mẫu lệnh ' + label, exact=True)).to_be_disabled()
            expect(page.get_by_label('Chu kỳ hỏi đáp trực tiếp', exact=True)).to_be_disabled()
            expect(page.get_by_label('Tự chụp màn hình', exact=True)).to_be_disabled()
            expect(page.get_by_role('button', name='Sửa mẫu lệnh', exact=True)).to_be_disabled()
            expect(page.get_by_role('button', name='Lưu cài đặt', exact=True)).to_be_disabled()
            page.keyboard.press('Escape')
            suggestions.hover()
            explain.click()
            expect(explain).to_be_hidden()
            expect(panel.locator('.chat-scroll')).to_contain_text('Answer to the question')
            suggestions.press('Enter')
            for section in ('.rt-suggestions', '.chat-scroll .message.bot', '.rt-summary'):
                source = panel.locator(section).last.locator('details.response-source')
                source.locator('summary').click()
                expect(source.get_by_text('Câu trả lời thứ 2')).to_be_visible()
            image_data = BytesIO(); Image.new('RGB', (200,120), '#247b59').save(image_data, format='PNG')
            panel.locator('input[type=file]').set_input_files({'name':'screen.png','mimeType':'image/png','buffer':image_data.getvalue()})
            expect(panel.locator('.composer .attachment-card')).to_have_count(1)
            panel.locator('.composer .attachment-preview').click()
            expect(page.get_by_role('dialog', name='Xem ảnh đính kèm')).to_be_visible()
            page.get_by_label('Đóng xem ảnh', exact=True).click()
            page.get_by_label('Câu hỏi ở tab Hỏi đáp trực tiếp', exact=True).fill('My manual follow-up')
            panel.get_by_role('button', name='Gửi', exact=True).click()
            expect(panel.locator('.chat-scroll .message.bot')).to_have_count(2)
            expect(panel.locator('.chat-scroll .message.bot').last).to_contain_text('Answer to the question')
            expect(panel.locator('.chat-scroll .attachment-card')).to_have_count(1)
            fixture.add_line('Second transcript for new summary')
            fixture.due()
            expect(panel.locator('.rt-summary')).to_have_count(2, timeout=10000)
            panel.get_by_role('button', name='Dừng', exact=True).click()
            expect(panel.get_by_role('button', name='Bắt đầu', exact=True)).to_be_enabled()
            page.reload()
            tab_button(page, 'Hỏi đáp trực tiếp').click()
            expect(panel.locator('.rt-summary')).to_have_count(2)
            expect(panel.locator('.chat-scroll .message.bot')).to_have_count(2)
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp trực tiếp')
            expect(page.get_by_label('Chu kỳ hỏi đáp trực tiếp', exact=True)).to_have_value('5')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Gợi ý', exact=True)).to_have_value('2')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Trả lời', exact=True)).to_have_value('-1')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Tóm tắt', exact=True)).to_have_value('0')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Tóm tắt', exact=True)).to_be_enabled()
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Gợi ý', exact=True)).to_be_enabled()
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Trả lời', exact=True)).to_be_enabled()
            for kind, label in [('actions', 'Gợi ý hành động'), ('summary', 'Tóm tắt')]:
                expect(page.get_by_label('Mẫu lệnh ' + label, exact=True)).to_have_value('Meeting ' + kind)
            assert fixture.calls[0][1].startswith('BROWSER ')
            assert fixture.calls[1][1].startswith('BROWSER ')
            expect(page.get_by_role('button', name='Lưu cài đặt', exact=True)).to_be_enabled()
            for (key, prompt, _, _), (_, power) in zip(fixture.calls, fixture.powers, strict=True):
                expected = 0 if key == 'summary-tab' else 2 if prompt.startswith('BROWSER ACTIONS') else None
                assert power == expected, (key, power, expected)
            page.screenshot(path='cache/realtime-chat-settings.png')
            page.keyboard.press('Escape')
            for theme in ('light', 'dark'):
                page.evaluate('(theme) => document.documentElement.dataset.theme=theme', theme)
                page.wait_for_timeout(350)
                page.screenshot(path=f'cache/realtime-chat-{theme}.png')
                expect(page.get_by_label('Câu hỏi ở tab Hỏi đáp trực tiếp', exact=True)).to_be_in_viewport()
                expect(panel.locator('.rt-summary-column')).to_be_in_viewport()
                expect(suggestions).to_have_css('background-color', 'rgb(20, 92, 70)')
            page.set_viewport_size({'width':760, 'height':900})
            expect(page.get_by_label('Câu hỏi ở tab Hỏi đáp trực tiếp', exact=True)).to_be_in_viewport()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not errors, errors
            assert not fixture.rt.state(fixture.cid)['running']
            from caption.chatgpt import ChatGPTVerificationRequired
            fixture.add_line('Transcript for retry')
            with patch('web_api.realtime_chat.chatgpt.ask', side_effect=ChatGPTVerificationRequired()):
                fixture.start()
                fixture.wait_for(lambda: fixture.failed('actions') and fixture.failed('summary'))
                fixture.post(fixture.base + '/stop')
                fixture.wait_for(lambda: not any(fixture.rt.busy.values()))
            expect(status_button).to_have_attribute('title', 'Lỗi Chat realtime')
            expect(status_button).to_have_css('background-color', 'rgb(150, 60, 42)')
            expect(panel.locator('.rt-lane-error')).to_have_count(2)
            page.set_viewport_size({'width':390, 'height':760})
            expect(suggestions).to_be_in_viewport(ratio=1)
            expect(status_button).to_be_in_viewport(ratio=1)
            status_button.click()
            expect(status_panel).to_be_in_viewport(ratio=1)
            expect(status_panel.get_by_role('alert')).to_have_count(2)
            expect(status_panel.get_by_role('alert').first).to_contain_text('Verify you are human')
            expect(status_panel.get_by_role('alert').last).to_contain_text('Thử lại')
            page.keyboard.press('Escape')
            expect(status_panel).to_be_hidden()
            popup = browser.new_page(viewport={'width': 900, 'height': 600})
            popup.goto(f'http://127.0.0.1:{port}/?realtime_popup={fixture.cid}')
            popup.locator('.rt-summary-column').get_by_role('button', name='Thử lại', exact=True).click()
            expect(panel.locator('.rt-summary-column .rt-lane-error')).to_have_count(0)
            expect(popup.locator('.rt-chat-column .rt-lane-error')).to_have_count(1)
            panel.locator('.rt-chat-column').get_by_role('button', name='Thử lại', exact=True).click()
            expect(popup.locator('.rt-lane-error')).to_have_count(0)
            assert not fixture.rt.state(fixture.cid)['running']
            assert all('Transcript for retry' in call[1] for call in fixture.calls[-2:])
            popup.close()
            expect(status_button).to_have_attribute('title', 'Trạng thái Chat realtime')

            # Verify actual scroll positions as the lanes receive separate updates.
            page.set_viewport_size({'width':1440, 'height':1000})
            chat_scroll = panel.locator('.chat-scroll')
            summary_scroll = panel.locator('.rt-summaries')
            def append_reply(kind, title):
                event = fixture.rt.store.create(fixture.cid, kind)
                fixture.rt.store.update(event, 'done', title + '\n\n' + 'A paragraph that can be scrolled.\n\n' * 40)

            def wait_at_bottom(selector):
                page.wait_for_function('''selector => {
                    const box = document.querySelector(selector);
                    return box.scrollTop > 0 && box.scrollHeight - box.clientHeight - box.scrollTop < 2;
                }''', arg=selector)

            append_reply('chat', 'Long chat')
            append_reply('summary', 'Long summary')
            expect(chat_scroll).to_contain_text('Long chat')
            wait_at_bottom('.rt-summaries')
            assert chat_scroll.evaluate('box => box.scrollTop') == 0
            before_scroll = floating.bounding_box()
            summary_scroll.evaluate('box => { box.scrollTop = 0 }')
            assert floating.bounding_box() == before_scroll
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp trực tiếp')
            follow_chat.check()
            wait_at_bottom('.chat-scroll')
            chat_scroll.evaluate('box => { box.scrollTop = 0 }')
            append_reply('summary', 'Summary-only update')
            expect(summary_scroll).to_contain_text('Summary-only update')
            wait_at_bottom('.rt-summaries')
            assert chat_scroll.evaluate('box => box.scrollTop') == 0
            follow_summary.uncheck()
            summary_scroll.evaluate('box => { box.scrollTop = 0 }')
            append_reply('chat', 'Chat update')
            append_reply('summary', 'Summary with follow off')
            expect(summary_scroll).to_contain_text('Summary with follow off')
            wait_at_bottom('.chat-scroll')
            assert summary_scroll.evaluate('box => box.scrollTop') == 0
            page.keyboard.press('Escape')

            # Existing replies use the same renderer and normalization in both tabs.
            markdown = r'''## Markdown parity

Inline math \(x^2\).

\[ y = \frac{1}{2} \]

| Key | Value |
| --- | --- |
| k | **text** |

```python
tex = r"\(literal\)"
```'''
            fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', markdown, kind='chat')
            for kind in ('chat', 'summary'):
                event = fixture.rt.store.create(fixture.cid, kind, 'Markdown example' if kind == 'chat' else '')
                fixture.rt.store.update(event, 'done', markdown)
            page.set_viewport_size({'width':1440, 'height':1000})
            realtime = panel.locator('.response-markdown').filter(has_text='Markdown parity')
            expect(realtime).to_have_count(2)
            expect(realtime.locator('.katex')).to_have_count(4)
            expect(realtime.locator('table')).to_have_count(2)
            expect(realtime.locator('pre code').first).to_contain_text(r'\(literal\)')
            realtime_html = [item.inner_html() for item in realtime.all()]
            settings = Settings.load()
            settings.chat_new_chat = True  # Viewing a saved reply needs no free Chrome tab.
            settings.save()
            page.reload()
            tab_button(page, 'Hỏi đáp').click()
            regular = page.locator('.response-markdown').filter(has_text='Markdown parity')
            expect(regular.locator('.katex')).to_have_count(2)
            assert realtime_html == [regular.inner_html()] * 2
            for _ in range(2):
                tab_button(page, 'Hỏi đáp trực tiếp').click()
                reply = panel.locator('.message.bot').filter(has_text='Markdown parity')
                reply.get_by_role('button', name='Nghiên cứu theo nhánh', exact=True).click()
                answer = page.locator('.research-answer .response-markdown')
                expect(answer).to_contain_text('Markdown parity')
                expect(answer.locator('.katex')).to_have_count(2)
                expect(page.get_by_role('button', name='Tạo nhánh con', exact=True)).to_be_enabled()
            assert len(fixture.service.research.store.list(fixture.cid)) == 1
            page.get_by_role('button', name='Cuộc hội thoại mới', exact=True).click()
            naming = page.get_by_role('dialog', name='Tạo cuộc hội thoại mới', exact=True)
            naming.get_by_label('Tên cuộc hội thoại').fill('Realtime defaults')
            naming.get_by_role('button', name='Tạo cuộc hội thoại', exact=True).click()
            expect(page.get_by_role('heading', name='Realtime defaults', exact=True)).to_be_visible()
            tab_button(page, 'Hỏi đáp trực tiếp').click()
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp trực tiếp')
            expect(follow_chat).not_to_be_checked()
            expect(follow_summary).to_be_checked()
            expect(panel.locator('.chat-scroll .message.bot')).to_have_count(0)
            expect(page.get_by_label('Chu kỳ hỏi đáp trực tiếp', exact=True)).to_have_value('5')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Gợi ý', exact=True)).to_have_value('2')
            expect(page.get_by_label('Mẫu lệnh Gợi ý hành động', exact=True)).to_have_value('Meeting actions')
            assert opened.call_count == 2
            browser.close()
            print('Chat realtime browser checks passed, including identical Chat and realtime Markdown for math, tables and code.')
    finally:
        server.should_exit = True; thread.join(timeout=10); fixture.tearDown()


if __name__ == '__main__':
    main()
