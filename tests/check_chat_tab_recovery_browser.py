"""Real Chat UI/API with a closed-tab provider error; never send to real ChatGPT."""
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_web_api import WebApiTests
from test_chat_tab_recovery import tab
from caption import chatgpt
from caption.settings import Settings
from web_api.server import create_app


def main():
    fixture = WebApiTests(); fixture.setUp()
    settings = Settings.load()
    settings.chatgpt_selected_tab = 'closed'
    settings.chatgpt_selected_tab_title = 'Old ChatGPT'
    settings.chat_attach_transcript = False
    settings.chat_screenshot = False
    settings.save()
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline: raise AssertionError('Server did not start')
        time.sleep(.05)
    available = [tab('closed', 'Old ChatGPT'), tab('first', 'First ChatGPT'), tab('second', 'Second ChatGPT')]
    try:
        with patch('web_api.service.chatgpt.ask', side_effect=[chatgpt.ChatGPTTabClosed('Closed'), 'Answer after manual retry']) as ask, \
                patch('web_api.service.chatgpt.list_chrome_chatgpt_tabs', side_effect=lambda: list(available)) as scan, \
                sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []; page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            chosen = page.get_by_label('Hỏi đáp · Tab ChatGPT', exact=True)
            expect(chosen).to_have_value('closed')
            expect(chosen.locator('option[value="first"]')).to_have_count(1)
            scan.assert_called_once()
            available.pop(0)  # The tab closes between entering Chat and pressing Send.
            page.get_by_label('Hỏi đáp · Mức suy luận', exact=True).select_option('2')
            page.locator('.chat-composer textarea').fill('Keep my question for manual retry')
            page.get_by_role('button', name='Gửi', exact=True).click()
            chat_bell = page.get_by_role('button', name='Thông báo Hỏi đáp', exact=True)
            expect(chat_bell.locator('.job-notification-badge')).to_have_text('1')
            expect(page.locator('.workspace .job')).to_have_count(0)
            chat_bell.click()
            chat_notifications = page.get_by_role('dialog', name='Thông báo Hỏi đáp', exact=True)
            expect(chat_notifications.locator('.job.error')).to_contain_text('hiện tại đang chọn tab này: First ChatGPT')
            expect(chat_bell.locator('.job-notification-badge')).to_have_count(0)
            expect(chosen).to_have_value('first')
            expect(page.get_by_label('Hỏi đáp · Mức suy luận', exact=True)).to_have_value('2')
            assert Settings.load().chatgpt_selected_tab == 'first'
            page.wait_for_timeout(1500)
            ask.assert_called_once(); assert scan.call_count == 2
            assert len(fixture.service.jobs) == 1
            # Manual choice overrides the recovered tab only when Retry is clicked.
            page.get_by_label('Câu hỏi ở tab Hỏi đáp', exact=True).click()
            expect(chat_notifications).to_have_count(0)  # Clicking outside closes the list.
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            chosen.select_option('second')
            chat_bell.click()
            chat_notifications.get_by_role('button', name='Thử lại', exact=True).click()
            expect(chat_notifications.get_by_role('listitem').first).to_contain_text('Hỏi đáp · Hoàn tất')
            assert ask.call_count == 2
            assert ask.call_args.kwargs['selected_tab'] == 'second'
            assert [m.role for m in fixture.service.store.messages(fixture.cid)] == ['user', 'bot']
            page.reload()
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(chosen).to_have_value('first')  # Recovered selection was persisted.
            expect(chosen.locator('option[value="second"]')).to_have_count(1)
            assert scan.call_count == 3  # Reload checks the tab without resending the question.
            assert ask.call_count == 2 and not errors, errors
            with patch('web_api.service.chatgpt.open_new_chatgpt_tab', return_value=tab('fresh', 'Fresh ChatGPT')) as open_tab, \
                    patch('web_api.service.chatgpt.ask', return_value='Answer in a fresh tab') as new_ask:
                page.get_by_label('Cuộc hội thoại ChatGPT mới', exact=True).check()
                expect(chosen).to_be_disabled()
                expect(page.get_by_role('button', name='Tải lại danh sách tab Chrome', exact=True)).to_be_disabled()
                page.locator('.chat-composer textarea').fill('Use a fresh tab')
                page.get_by_role('button', name='Gửi', exact=True).click()
                expect(page.locator('.chat-scroll')).to_contain_text('Answer in a fresh tab')
                open_tab.assert_called_once()
                assert open_tab.call_args.kwargs['return_tab']
                assert new_ask.call_args.kwargs['selected_tab'] == 'fresh'
                assert new_ask.call_args.kwargs['new_chat'] is False
                page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
                page.get_by_label('Cuộc hội thoại ChatGPT mới', exact=True).uncheck()
                expect(chosen).to_be_enabled()
                expect(chosen).to_have_value('first')
                assert scan.call_count == 4

            stop_summary = threading.Event()
            with fixture.service.lock:
                for kind, job_id, status, detail in [
                    ('summary', 'demo-summary', 'working', 'Đang viết tóm tắt'),
                    ('vocab', 'demo-words', 'done', 'Đã giải thích từ'),
                    ('voca-save', 'demo-voca', 'done', 'Đã lưu từ vào Voca'),
                ]:
                    fixture.service.jobs[job_id] = dict(id=job_id, kind=kind, status=status, detail=detail, conversation_id=fixture.cid)
                fixture.service.job_cancel['demo-summary'] = stop_summary
            nav = page.locator('nav')
            nav.get_by_role('button', name='Tóm tắt', exact=True).click()
            summary_bell = page.get_by_role('button', name='Thông báo Tóm tắt', exact=True)
            expect(summary_bell.locator('.job-notification-running')).to_be_visible()
            summary_bell.click()
            summary_notifications = page.get_by_role('dialog', name='Thông báo Tóm tắt', exact=True)
            expect(summary_notifications.get_by_role('listitem')).to_have_count(1)
            expect(page.locator('.workspace .job')).to_have_count(0)
            with page.expect_response('**/jobs/demo-summary/cancel'):
                summary_notifications.get_by_role('button', name='Hủy', exact=True).click()
            assert stop_summary.is_set()
            page.keyboard.press('Escape')
            expect(summary_notifications).to_have_count(0)
            expect(summary_bell).to_be_focused()
            nav.get_by_role('button', name='Từ vựng', exact=True).click()
            words_bell = page.get_by_role('button', name='Thông báo Từ vựng', exact=True)
            expect(words_bell.locator('.job-notification-badge')).to_have_text('2')
            words_bell.click()
            words_notifications = page.get_by_role('dialog', name='Thông báo Từ vựng', exact=True)
            expect(words_notifications.get_by_role('listitem')).to_have_count(2)
            expect(words_notifications.get_by_role('listitem').first).to_contain_text('Đã lưu từ vào Voca')
            expect(words_notifications.get_by_role('listitem').last).to_contain_text('Đã giải thích từ')
            expect(page.locator('.workspace .job')).to_have_count(0)
            page.set_viewport_size({'width': 620, 'height': 800})
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            expect(words_notifications).to_be_in_viewport(ratio=1)
            page.keyboard.press('Escape')
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(page.get_by_role('dialog', name='Cài đặt Từ vựng', exact=True)).to_be_in_viewport(ratio=1)
            page.set_viewport_size({'width': 1440, 'height': 1000})

            for label in ('Bản ghi', 'Hỏi đáp', 'Nghiên cứu theo nhánh', 'Tóm tắt',
                          'Bản dịch', 'Từ vựng', 'Hỏi đáp trực tiếp'):
                nav.get_by_role('button', name=label, exact=True).click()
                gear = page.get_by_role('button', name='Cài đặt ' + label, exact=True)
                bell = page.get_by_role('button', name='Thông báo ' + label, exact=True)
                settings = page.get_by_role('dialog', name='Cài đặt ' + label, exact=True)
                expect(gear).to_have_attribute('aria-expanded', 'false')
                gear.click()
                expect(settings).to_be_in_viewport(ratio=1)
                bell.focus()
                page.keyboard.press('Enter')
                expect(settings).to_be_hidden()
                expect(bell).to_have_attribute('aria-expanded', 'true')
                page.keyboard.press('Escape')
                expect(bell).to_be_focused()
            page.get_by_role('button', name='Tập trung đọc', exact=True).click()
            gear.click()
            expect(settings.get_by_label('Chu kỳ hỏi đáp trực tiếp')).to_be_visible()
            settings.get_by_role('button', name='Đóng cài đặt hỏi đáp trực tiếp').click()
            expect(gear).to_be_focused()
            assert not errors, errors
            browser.close()
            print('Chat recovery, notifications per tab, unread counts, Cancel, Retry, Escape and compact layout passed.')
    finally:
        server.should_exit = True; thread.join(10); fixture.tearDown()


if __name__ == '__main__':
    main()
