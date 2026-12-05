"""Real Chat UI/API with a closed-tab provider error; never send to real ChatGPT."""
from workspace_navigation import open_tab_menu, tab_button, toggle_tab_settings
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
            tab_button(page, 'Hỏi đáp').click()
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp')
            chosen = page.get_by_label('Hỏi đáp · Tab ChatGPT', exact=True)
            expect(chosen).to_have_value('closed')
            expect(chosen.locator('option[value="first"]')).to_have_count(1)
            scan.assert_called_once()
            available.pop(0)  # The tab closes between entering Chat and pressing Send.
            page.get_by_label('Hỏi đáp · Mức suy luận', exact=True).select_option('2')
            page.locator('.chat-composer textarea').fill('Keep my question for manual retry')
            page.get_by_role('button', name='Gửi', exact=True).click()
            chat_bell = page.get_by_role('button', name='Thông báo', exact=True)
            expect(chat_bell.locator('.job-notification-badge')).to_have_text('1')
            expect(page.locator('.workspace .job')).to_have_count(0)
            chat_bell.click()
            chat_notifications = page.get_by_role('dialog', name='Thông báo', exact=True)
            expect(chat_notifications.locator('.job.error')).to_contain_text('hiện tại đang chọn tab này: First ChatGPT')
            expect(chat_bell.locator('.job-notification-badge')).to_have_count(0)
            assert Settings.load().chatgpt_selected_tab == 'first'
            page.wait_for_timeout(1500)
            ask.assert_called_once(); assert scan.call_count == 2
            assert len(fixture.service.jobs) == 1
            # Manual choice overrides the recovered tab only when Retry is clicked.
            page.get_by_label('Câu hỏi ở tab Hỏi đáp', exact=True).click()
            expect(chat_notifications).to_have_count(0)  # Clicking outside closes the list.
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp')
            expect(chosen).to_have_value('first')
            expect(page.get_by_label('Hỏi đáp · Mức suy luận', exact=True)).to_have_value('2')
            chosen.select_option('second')
            chat_bell.click()
            chat_notifications.get_by_role('button', name='Thử lại', exact=True).click()
            expect(chat_notifications.get_by_role('listitem').first).to_contain_text('Hỏi đáp · Hoàn tất')
            assert ask.call_count == 2
            assert ask.call_args.kwargs['selected_tab'] == 'second'
            assert [m.role for m in fixture.service.store.messages(fixture.cid)] == ['user', 'bot']
            page.reload()
            tab_button(page, 'Hỏi đáp').click()
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp')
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
                toggle_tab_settings(page, 'Cài đặt Hỏi đáp')
                page.get_by_label('Cuộc hội thoại ChatGPT mới', exact=True).uncheck()
                expect(chosen).to_be_enabled()
                expect(chosen).to_have_value('first')
                assert scan.call_count == 4

            stop_summary = threading.Event()
            notice = page.locator('.job-notification-preview')
            expect(notice).to_have_count(0, timeout=15000)
            chat_bell.click()
            expect(chat_bell.locator('.job-notification-badge')).to_have_count(0)
            page.keyboard.press('Escape')
            workspace_menu = page.locator('[data-workspace-menu]')
            expect(workspace_menu.locator('.workspace-current-tab')).to_have_text('Hỏi đáp')
            with fixture.service.lock:
                for kind, job_id, status, detail in [
                    ('summary', 'demo-summary', 'working', 'Đang viết tóm tắt'),
                    ('vocab', 'demo-words', 'done', 'Đã giải thích từ'),
                    ('voca-save', 'demo-voca', 'done', 'Đã lưu từ vào Voca'),
                ]:
                    fixture.service.jobs[job_id] = dict(id=job_id, kind=kind, status=status, detail=detail, conversation_id=fixture.cid)
                fixture.service.job_cancel['demo-summary'] = stop_summary
            expect(notice).to_contain_text('Từ vựng · Hoàn tất')
            expect(notice).to_contain_text('Đã lưu từ vào Voca', timeout=5000)
            expect(notice).to_have_count(0, timeout=4000)
            expect(chat_bell.locator('.job-notification-badge')).to_have_text('2')
            chat_bell.click()
            summary_notifications = chat_notifications.get_by_role('listitem').filter(has_text='Đang viết tóm tắt')
            expect(page.locator('.workspace .job')).to_have_count(0)
            with page.expect_response('**/jobs/demo-summary/cancel'):
                summary_notifications.get_by_role('button', name='Hủy', exact=True).click()
            assert stop_summary.is_set()
            page.keyboard.press('Escape')
            expect(chat_notifications).to_have_count(0)
            expect(chat_bell).to_be_focused()
            expect(chat_bell.locator('.job-notification-badge')).to_have_count(0)
            event = fixture.service.realtime_chat.store.create(fixture.cid, 'summary')
            fixture.service.realtime_chat.store.update(event, 'done', 'Realtime summary', 'Background summary complete')
            expect(notice).to_contain_text('Background summary complete')
            expect(notice).to_have_count(0, timeout=4000)
            chat_bell.click()
            expect(chat_notifications.get_by_role('listitem').filter(has_text='Đã lưu từ vào Voca')).to_have_count(1)
            expect(chat_notifications.get_by_role('listitem').filter(has_text='Background summary complete')).to_have_count(1)
            expect(page.locator('.workspace .job')).to_have_count(0)
            page.set_viewport_size({'width': 620, 'height': 800})
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            expect(chat_notifications).to_be_in_viewport(ratio=1)
            page.keyboard.press('Escape')
            toggle_tab_settings(page, 'Cài đặt Từ vựng')
            tabs_menu = page.locator('.workspace-tab-menu')
            words_settings = page.get_by_role('dialog', name='Cài đặt Từ vựng', exact=True)
            expect(tabs_menu).to_be_in_viewport(ratio=1)
            expect(words_settings).to_be_in_viewport(ratio=1)
            menu_rect, panel_rect = tabs_menu.bounding_box(), words_settings.bounding_box()
            assert menu_rect['x'] == panel_rect['x']
            assert panel_rect['y'] >= menu_rect['y'] + menu_rect['height']
            page.set_viewport_size({'width': 1440, 'height': 1000})

            page.keyboard.press('Escape')
            workspace_menu.hover()
            expect(page.locator('.workspace-tab-menu')).to_be_visible()
            page.get_by_role('button', name='Tập trung đọc', exact=True).hover()
            expect(page.locator('.workspace-tab-menu')).to_be_hidden()
            workspace_menu.click()
            page.get_by_role('button', name='Tập trung đọc', exact=True).hover()
            expect(page.locator('.workspace-tab-menu')).to_be_visible()
            expect(open_tab_menu(page).locator('[data-workspace-tab]')).to_have_count(7)
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp trực tiếp')
            settings = page.get_by_role('dialog', name='Cài đặt Hỏi đáp trực tiếp', exact=True)
            realtime_gear = page.get_by_role('button', name='Cài đặt Hỏi đáp trực tiếp', exact=True)
            expect(realtime_gear.locator('svg.lucide-settings')).to_be_visible()
            expect(page.locator('.sidebar-bottom').get_by_role('button', name='Cài đặt', exact=True).locator('svg.lucide-settings')).to_be_visible()
            expect(realtime_gear).to_have_attribute('aria-expanded', 'true')
            menu_rect, panel_rect = tabs_menu.bounding_box(), settings.bounding_box()
            assert menu_rect['y'] == panel_rect['y']
            assert panel_rect['x'] >= menu_rect['x'] + menu_rect['width']
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(words_settings).to_be_visible()
            expect(settings).to_be_hidden()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(words_settings).to_be_hidden()
            expect(tabs_menu).to_be_visible()
            realtime_gear.click()
            interval = settings.get_by_label('Chu kỳ hỏi đáp trực tiếp')
            interval.fill('45')
            with page.expect_response('**/realtime-chat/settings') as save:
                settings.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            assert save.value.ok and save.value.json()['interval'] == 45
            expect(workspace_menu.locator('.workspace-current-tab')).to_have_text('Hỏi đáp')
            expect(page.locator('.chat-composer')).to_be_visible()
            chat_bell.focus()
            page.keyboard.press('Enter')
            expect(settings).to_be_hidden()
            expect(chat_notifications).to_be_visible()
            page.keyboard.press('Escape')
            page.get_by_role('button', name='Tập trung đọc', exact=True).click()
            expect(chat_bell).to_be_visible()
            toggle_tab_settings(page, 'Cài đặt Hỏi đáp trực tiếp')
            expect(settings.get_by_label('Chu kỳ hỏi đáp trực tiếp')).to_be_visible()
            settings.get_by_role('button', name='Đóng cài đặt hỏi đáp trực tiếp').click()
            expect(realtime_gear).to_be_focused()
            expect(tabs_menu).to_be_visible()
            assert not errors, errors
            browser.close()
            print('Chat recovery, background notifications, menu, independent settings and compact layout passed.')
    finally:
        server.should_exit = True; thread.join(10); fixture.tearDown()


if __name__ == '__main__':
    main()
