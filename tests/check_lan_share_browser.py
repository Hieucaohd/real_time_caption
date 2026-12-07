"""Exercise the owner controls and both share modes on an actual LAN listener."""
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
import uvicorn

from caption.settings import Settings
from test_web_api import WebApiTests
from web_api.lan_shares import LanShares, lan_addresses
from web_api.server import create_app


def main():
    fixture = WebApiTests()
    fixture.setUp()
    settings = Settings.load()
    settings.web_language = 'vi'
    settings.save()
    transcript = fixture.service.conversation(fixture.cid).folder / 'transcript.txt'
    transcript.write_text('[2026-12-07 00:00:00] Initial test caption\n', encoding='utf-8')
    fixture.service.store.add_message(fixture.cid, 'user', 'You', 'A shared question')
    fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', '**Shared answer**\n\n```text\nsample\n```')
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    worker = threading.Thread(target=server.run, daemon=True)
    try:
        # Use an isolated port so the test does not reuse any user share listener.
        with patch('web_api.server.LanShares', side_effect=lambda service, assets: LanShares(service, assets, port=0)):
            worker.start()
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Owner test server did not start')
                time.sleep(.05)

        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            owner = browser.new_page(viewport={'width': 1280, 'height': 800})
            owner.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            owner.get_by_role('button', name='Tùy chọn Shared lesson', exact=True).click()
            owner.get_by_role('button', name='Chia sẻ qua mạng nội bộ', exact=True).click()
            dialog = owner.get_by_role('dialog', name='Chia sẻ qua mạng nội bộ')
            expect(dialog).to_be_visible()
            addresses = lan_addresses()
            if not addresses:
                expect(dialog.get_by_label('Địa chỉ mạng nội bộ')).to_have_count(0)
                print('Owner sharing dialog passed. This host has no local IPv4 address for the reader test.')
                return
            dialog.get_by_label('Địa chỉ mạng nội bộ').select_option(addresses[0])
            dialog.get_by_role('button', name='Tạo liên kết 24 giờ').click()
            qr = dialog.get_by_role('img', name='Mã QR của liên kết chia sẻ')
            expect(qr).to_be_visible()
            assert qr.evaluate('image => image.complete && image.naturalWidth > 0')
            link = dialog.get_by_label('Liên kết chỉ đọc').input_value()
            owner.context.grant_permissions(['clipboard-read', 'clipboard-write'])
            dialog.get_by_role('button', name='Sao chép liên kết').click()
            expect(dialog.get_by_text('Đã sao chép liên kết.')).to_be_visible()
            assert owner.evaluate('navigator.clipboard.readText()') == link

            phone = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
            errors = []
            phone.on('pageerror', lambda error: errors.append(str(error)))
            phone.goto(link)
            expect(phone.get_by_role('heading', name='Shared lesson')).to_be_visible()
            expect(phone.get_by_text('Initial test caption', exact=False)).to_be_visible()
            assert phone.evaluate('document.documentElement.scrollWidth === innerWidth')
            with transcript.open('a', encoding='utf-8') as stream:
                stream.write('[2026-12-07 00:00:01] New live caption\n')
            expect(phone.get_by_text('New live caption', exact=False)).to_be_visible()
            phone.get_by_role('button', name='Hỏi đáp', exact=True).click()
            expect(phone.get_by_text('Shared answer', exact=True)).to_be_visible()
            expect(phone.get_by_role('button', name='Copy code')).to_have_count(0)
            expect(phone.locator('textarea')).to_have_count(0)

            mode = dialog.get_by_label('Chế độ chia sẻ')
            mode.select_option('interactive')
            dialog.get_by_label('Địa chỉ mạng nội bộ').select_option(addresses[0])
            dialog.get_by_role('button', name='Tạo liên kết 24 giờ').click()
            interactive_link = dialog.get_by_label('Liên kết tương tác')
            expect(interactive_link).to_be_visible()
            guest = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
            guest.on('pageerror', lambda error: errors.append(str(error)))
            guest.goto(interactive_link.input_value())
            guest.get_by_label('Tên thiết bị').fill('Test phone')
            guest.get_by_role('button', name='Yêu cầu quyền thao tác').click()
            prompt = guest.get_by_text('Đang chờ chủ máy duyệt thiết bị. Mã đối chiếu', exact=False)
            expect(prompt).to_be_visible()
            expect(guest.locator('textarea')).to_have_count(0)
            code = prompt.locator('strong').inner_text()
            expect(dialog.get_by_text(code, exact=True)).to_be_visible()
            dialog.get_by_role('button', name='Duyệt Test phone').click()
            expect(guest.get_by_text('Thiết bị đã được duyệt')).to_be_visible()
            guest.get_by_role('button', name='Hỏi đáp', exact=True).click()
            with patch('web_api.service.llm.ask', return_value='Answer from the host') as ask:
                guest.get_by_role('textbox', name='Câu hỏi', exact=True).fill('A question from the guest')
                guest.get_by_role('button', name='Gửi câu hỏi').click()
                expect(guest.get_by_text('Answer from the host', exact=True)).to_be_visible(timeout=12000)
                self_options = ask.call_args.kwargs
                assert self_options['tab_name'].startswith('real-time-caption-lan-')
            dialog.get_by_role('button', name='Thu hồi quyền').click()
            expect(guest.get_by_text('Quyền thao tác đã bị thu hồi.')).to_be_visible()
            expect(guest.locator('textarea')).to_have_count(0)
            dialog.get_by_role('button', name='Dừng chia sẻ').click()
            expect(guest.get_by_text('Liên kết chia sẻ đã hết hạn hoặc đã bị thu hồi.')).to_be_visible()
            expect(phone.get_by_text('Shared answer', exact=True)).to_be_visible()

            mode.select_option('readonly')
            dialog.get_by_role('button', name='Dừng chia sẻ').click()
            expect(dialog.get_by_text('Đã dừng chia sẻ.')).to_be_visible()
            expect(phone.get_by_text('Liên kết chia sẻ đã hết hạn hoặc đã bị thu hồi.')).to_be_visible()
            expect(phone.get_by_text('Shared answer', exact=True)).to_have_count(0)
            assert not errors, errors
            browser.close()
        print('LAN browser checks passed for QR, mobile reading, device approval, host requests and independent revocation.')
    finally:
        server.should_exit = True
        worker.join(8)
        fixture.tearDown()


if __name__ == '__main__':
    main()
