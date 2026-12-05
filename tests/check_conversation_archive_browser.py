"""Download/import a complete conversation through Chrome using temporary data only."""
from workspace_navigation import tab_button, toggle_tab_settings
from pathlib import Path
import sys
import threading
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_conversation_archive import ConversationArchiveTests
from web_api.server import create_app


def main():
    fixture = ConversationArchiveTests(); fixture.setUp()
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline: raise RuntimeError('Test server did not start')
        time.sleep(.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1000}, accept_downloads=True)
            errors = []; page.on('pageerror', lambda e: errors.append(str(e)))
            page.route('**/api/chrome-tabs', lambda route: route.fulfill(json=[]))
            page.goto(f'http://127.0.0.1:{port}')
            expect(page.get_by_role('button', name='Xuất cuộc hội thoại', exact=True)).to_be_enabled()
            with page.expect_download() as download:
                page.get_by_role('button', name='Xuất cuộc hội thoại', exact=True).click()
            package = fixture.root / download.value.suggested_filename
            download.value.save_as(package)
            assert package.name.endswith('.rtc-conversation.zip')
            with zipfile.ZipFile(package) as archive:
                assert 'manifest.json' in archive.namelist()
                assert 'files/attachments/ảnh.png' in archive.namelist()
            # Exercise the actual Import button and native file-picker hook.
            with page.expect_file_chooser() as chooser:
                page.get_by_role('button', name='Nhập cuộc hội thoại', exact=True).click()
            chooser.value.set_files(str(package))
            expect(page.locator('.conversation-list .conversation')).to_have_count(2)
            expect(page.get_by_text('Đã import bản sao hội thoại: Shared lesson', exact=True)).to_be_visible()
            new_cid = page.evaluate("localStorage.getItem('rtc-conversation')")
            assert new_cid != fixture.cid
            expect(page.locator('.transcript')).to_contain_text('Second part')
            tab_button(page, 'Hỏi đáp').click()
            expect(page.locator('.chat-scroll')).to_contain_text('Alpha concept')
            expect(page.locator('.attachments .attachment-card')).to_have_count(1)
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            page.wait_for_function("CSS.highlights.get('rtc-branch-marks')?.size === 1")
            expect(page.locator('.research-answer')).to_contain_text('Alpha concept')
            toggle_tab_settings(page, 'Cài đặt Nghiên cứu theo nhánh')
            page.get_by_label('Hiện nút đã ẩn (2)', exact=True).check()
            page.keyboard.press('Escape')
            page.get_by_label('Tìm nút', exact=True).fill('Deeper')
            page.locator('.research-search-results button').first.click()
            expect(page.locator('.research-detail')).to_contain_text('Đã nhập từ thiết bị khác')
            assert not fixture.service.research.active
            # Invalid uploads keep the current selection and existing data intact.
            page.get_by_label('Chọn tệp cuộc hội thoại để nhập', exact=True).set_input_files({
                'name':'broken.zip', 'mimeType':'application/zip', 'buffer':b'broken'})
            expect(page.get_by_text('Không import được gói hội thoại:', exact=False)).to_be_visible()
            expect(page.locator('.conversation-list .conversation')).to_have_count(2)
            assert page.evaluate("localStorage.getItem('rtc-conversation')") == new_cid
            # Reload proves both the new conversation and its research metadata are durable.
            page.reload()
            expect(page.locator('.conversation-list .conversation')).to_have_count(2)
            assert len(fixture.research.list(new_cid)) == 3
            assert len(fixture.store.messages(fixture.cid)) == 4
            expect(page.locator('.header-actions > .reading-focus-toggle')).to_have_count(1)
            expect(page.locator('.header-actions .job-notification-trigger')).to_have_count(1)
            other_card = page.locator('.conversation-list .conversation:not(.selected)')
            other_menu = other_card.locator('.conversation-actions-popover')
            other_more = other_card.get_by_role('button', name='Tùy chọn Shared lesson', exact=True)
            other_more.press('Enter')
            expect(other_menu.get_by_role('button')).to_have_text(['Đổi tên', 'Lưu trữ', 'Mở thư mục'])
            expect(other_menu).to_be_in_viewport()
            page.keyboard.press('Escape')
            expect(other_menu).to_be_hidden()
            other_more.click()
            other_menu.get_by_role('button', name='Đổi tên', exact=True).click()
            naming = page.get_by_role('dialog', name='Đổi tên cuộc hội thoại', exact=True)
            expect(naming.get_by_label('Tên cuộc hội thoại')).to_have_value('Shared lesson')
            naming.get_by_role('button', name='Hủy', exact=True).click()
            folder_path = f'/api/conversations/{fixture.cid}/open-folder'
            page.route('**' + folder_path, lambda route: route.fulfill(json={'ok': True}))
            other_more.click()
            with page.expect_request(lambda request: request.method == 'POST' and request.url.endswith(folder_path)):
                other_menu.get_by_role('button', name='Mở thư mục', exact=True).click()
            assert page.evaluate("localStorage.getItem('rtc-conversation')") == new_cid
            other_card.locator('.conversation-select').click()
            archived_card = page.locator('.conversation-list .conversation:not(.selected)')
            archived_card.get_by_role('button', name='Tùy chọn Shared lesson', exact=True).click()
            archived_card.get_by_role('button', name='Lưu trữ', exact=True).click()
            expect(page.locator('.conversation-list .conversation')).to_have_count(1)
            assert page.evaluate("localStorage.getItem('rtc-conversation')") == fixture.cid
            page.reload()
            expect(page.locator('.conversation-list .conversation')).to_have_count(1)
            page.get_by_role('button', name='Đã lưu trữ', exact=True).click()
            archive = page.get_by_role('dialog', name='Hội thoại đã lưu trữ', exact=True)
            archive.get_by_role('button', name='Shared lesson', exact=True).click()
            expect(archive).to_have_count(0)
            tab_button(page, 'Bản ghi').click()
            expect(page.locator('.transcript')).to_contain_text('Second part')
            assert page.evaluate("localStorage.getItem('rtc-conversation')") == new_cid
            page.get_by_role('button', name='Đã lưu trữ', exact=True).click()
            archive.get_by_role('button', name='Tùy chọn Shared lesson', exact=True).click()
            archive.get_by_role('button', name='Khôi phục', exact=True).click()
            expect(archive).to_contain_text('Chưa có hội thoại đã lưu trữ.')
            expect(page.locator('.conversation-list .conversation')).to_have_count(2)
            archive.get_by_role('button', name='Đóng mục lưu trữ', exact=True).click()
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            page.wait_for_function("getComputedStyle(document.querySelector('.conversation-transfer button')).backgroundColor === 'rgb(34, 42, 37)'")
            page.screenshot(path='cache/conversation-transfer.png')
            page.set_viewport_size({'width':390, 'height':844})
            expect(page.get_by_role('button', name='Xuất cuộc hội thoại', exact=True)).to_be_in_viewport()
            expect(page.get_by_role('button', name='Nhập cuộc hội thoại', exact=True)).to_be_in_viewport()
            page.get_by_role('button', name='Thu gọn thanh hội thoại', exact=True).click()
            page.get_by_role('button', name='Mở danh sách hội thoại', exact=True).click()
            active_card = page.locator('.conversation-list .conversation.selected')
            active_card.get_by_role('button', name='Tùy chọn Shared lesson', exact=True).click()
            expect(active_card.get_by_role('button', name='Mở thư mục', exact=True)).to_be_in_viewport()
            page.keyboard.press('Escape')
            page.get_by_role('button', name='Đã lưu trữ', exact=True).click()
            expect(archive).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not errors, errors
            browser.close()
            print('Conversation browser checks passed: ZIP transfer, archive, restore, reload, and narrow/dark controls.')
    finally:
        server.should_exit = True; thread.join(timeout=10); fixture.tearDown()


if __name__ == '__main__': main()
