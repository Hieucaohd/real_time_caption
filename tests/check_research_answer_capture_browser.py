"""Capture the reader's visible pixels in isolated Chrome and archive them with a child."""
from workspace_navigation import tab_button
from io import BytesIO
from pathlib import Path
import socket
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from caption.settings import Settings
from test_web_api import WebApiTests
from web_api.server import create_app


def main():
    fixture = WebApiTests()
    fixture.setUp()
    settings = Settings.load()
    settings.web_language = 'vi'
    settings.save()
    fixture.service.busy = True
    store = fixture.service.research.store
    store.save_defaults({'attach_transcript': False, 'screenshot': True})
    text = '\n\n'.join(f'Explanation {index} with inline math $x^2$.' for index in range(100))
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', text)
    root = store.import_answer(fixture.cid, mid)
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        debug_port = listener.getsockname()[1]
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() > deadline:
                raise RuntimeError('Test server did not start')
            time.sleep(.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        with sync_playwright() as p, patch('caption.chatgpt.CDP_URL', f'http://127.0.0.1:{debug_port}'):
            context = p.chromium.launch_persistent_context(fixture.root / 'chrome-test', channel='chrome',
                headless=True, args=[f'--remote-debugging-port={debug_port}'], viewport={'width': 1440, 'height': 734},
                base_url=f'http://127.0.0.1:{port}')
            page = context.pages[0]
            page.route('**/api/chrome-tabs', lambda route: route.fulfill(json=[{'key': 'test', 'title': 'Test'}]))
            page.goto(f'http://127.0.0.1:{port}')
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            button = page.get_by_role('button', name='Tạo nhánh con', exact=True)
            dialog = page.get_by_role('dialog', name='Tạo nhánh con', exact=True)
            button.click()
            dialog.get_by_role('button', name='Gửi câu hỏi bằng AI', exact=True).click()
            expect(dialog.get_by_role('heading')).to_be_focused()
            assert dialog.locator('.modal-body').evaluate('el => el.scrollTop') == 0
            expect(dialog.locator('.composer-files')).to_be_empty()
            dialog.get_by_role('button', name='Đóng tạo nhánh', exact=True).click()

            # Inherit Ollama, then switch just this conversation's research tab
            # back to ChatGPT before the selected excerpt is captured.
            settings.llm_provider = 'ollama'
            settings.ollama_base_url = 'http://127.0.0.1:11434/v1'
            settings.ollama_model = 'test-model'
            settings.ollama_setup_complete = True
            settings.save()
            store.save_defaults({'attach_transcript': False, 'screenshot': True, 'tab_mode': 'new'})
            page.reload()
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            reader = page.locator('.research-reading')
            answer = page.locator('.research-answer')
            page.add_style_tag(content='.research-answer { background: #21a566 !important } .research-reading { background: #f000cd !important }')
            selection = answer.evaluate('''answer => {
                const reader = answer.parentElement.closest('.research-reading');
                reader.scrollTop = answer.offsetHeight / 3;
                const frame = reader.getBoundingClientRect();
                const paragraph = [...answer.querySelectorAll('p')].find(el => {
                    const rect = el.getBoundingClientRect();
                    return rect.top > frame.top + 10 && rect.bottom < frame.bottom - 10;
                });
                const range = new Range();
                range.setStart(paragraph.firstChild, 0);
                range.setEnd(paragraph.firstChild, 'Explanation'.length);
                window.getSelection().removeAllRanges();
                window.getSelection().addRange(range);
                const rect = range.getBoundingClientRect();
                return {x: rect.left + 4, y: rect.top + 4};
            }''')
            panel_height = reader.evaluate('el => el.clientHeight')
            scroll = reader.evaluate('el => el.scrollTop')
            page.mouse.click(selection['x'], selection['y'], button='right')
            menu_item = page.get_by_role('menuitem', name='Tạo nhánh từ đoạn đã chọn', exact=True)
            menu_item.click()
            provider = dialog.get_by_role('combobox', name='Cách gửi câu hỏi', exact=True)
            expect(provider.locator('option:checked')).to_have_text('Ollama LAN')
            provider.select_option('chatgpt')
            with page.expect_response('**/capture-answer') as screenshot:
                dialog.get_by_role('button', name='Gửi câu hỏi bằng AI', exact=True).click()
            response = screenshot.value
            assert response.ok, response.text()
            image_url = f"/api/conversations/{fixture.cid}/files/{response.json()['path']}"
            png = page.request.get(image_url).body()
            with Image.open(BytesIO(png)) as image:
                assert image.width < 1440 and abs(image.height - panel_height) <= 2, image.size
                assert image.getpixel((image.width - 5, 5))[:3] == (33, 165, 102)
                assert all(color != (240, 0, 205) for _, color in image.convert('RGB').getcolors(image.width * image.height))
            assert reader.evaluate('el => el.scrollTop') == scroll
            expect(dialog.locator('.attachment-preview img')).to_be_visible()
            tabs = dialog.get_by_label('Nghiên cứu theo nhánh · Tab ChatGPT', exact=True)
            expect(tabs).to_be_enabled()
            expect(tabs).to_have_value('test')
            expect(dialog.get_by_label('Nghiên cứu theo nhánh · Mức suy luận', exact=True)).to_be_enabled()
            assert fixture.service.llm_settings(fixture.cid, 'research').llm_provider == 'chatgpt'
            assert fixture.service.llm_settings(fixture.cid, 'chat').llm_provider == 'ollama'
            assert store.defaults()['tab_mode'] == 'new'
            expect(dialog.get_by_label('Tự chụp màn hình', exact=True)).not_to_be_checked()
            expect(dialog.get_by_role('textbox', name='Câu hỏi nhánh')).to_have_value('Explanation')
            with page.expect_response('**/children') as queued:
                dialog.get_by_role('button', name='Xếp hàng 1 nhánh', exact=True).click()
            assert queued.value.ok, queued.value.text()
            expect(dialog).to_have_count(0)
            child, = [node for node in store.list(fixture.cid) if node['parent_id'] == root['id']]
            url = f"/api/conversations/{fixture.cid}/research/{child['id']}/attachments/0"
            assert page.request.get(url).body() == png
            context.close()
        print('Visible research answer was cropped and archived with the child in Chrome.')
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        fixture.tearDown()


if __name__ == '__main__':
    main()
