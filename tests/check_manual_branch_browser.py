"""Create a manual child and follow its saved excerpt link in an isolated Chrome."""
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
import uvicorn

from caption.settings import Settings
from test_web_api import WebApiTests
from web_api.server import create_app
from workspace_navigation import tab_button


def main():
    fixture = WebApiTests()
    fixture.setUp()
    settings = Settings.load()
    settings.web_language = 'vi'
    settings.llm_provider = 'openrouter'
    settings.openrouter_setup_complete = True
    settings.openrouter_api_key = ''
    settings.chatgpt_login_status = 'signed_out'
    settings.save()
    store = fixture.service.research.store
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'The parent discusses **alpha** here.')
    parent = store.import_answer(fixture.cid, mid)
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() >= deadline:
                raise RuntimeError('Test server did not start')
            time.sleep(.05)
        base_url = f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}'
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 950})
            network = []
            page.on('request', lambda request: network.append(request.url))
            page.route('**/api/chrome-tabs', lambda route: route.fulfill(json=[]))
            page.goto(base_url)
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            answer = page.locator('.research-answer')
            selected = answer.get_by_text('alpha', exact=True)
            selected.evaluate('''element => {
                const range = document.createRange();
                range.selectNodeContents(element);
                const selection = window.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
            }''')
            selected.click(button='right')
            page.get_by_role('menuitem', name='Tạo nhánh từ đoạn đã chọn', exact=True).click()
            dialog = page.get_by_role('dialog', name='Tạo nhánh con', exact=True)
            expect(dialog.get_by_role('button', name='Gửi câu hỏi bằng AI')).to_have_count(0)
            expect(dialog.get_by_role('textbox', name='Câu hỏi', exact=True)).to_have_value('alpha')
            dialog.get_by_role('textbox', name='Câu hỏi', exact=True).fill('What is alpha?')
            raw = '**Manual answer** with \\(x^2\\).  \n\nSecond paragraph.\n'
            dialog.get_by_role('textbox', name='Câu trả lời', exact=True).fill(raw)
            with page.expect_response('**/manual-child') as confirmation:
                dialog.get_by_role('button', name='Lưu node', exact=True).click()
            response = confirmation.value
            assert response.status == 201, response.text()
            node = response.json()
            assert (node['parent_id'], node['status'], node['answer']) == (parent['id'], 'done', raw)
            expect(dialog).to_have_count(0)
            expect(page.locator(f'[data-node-id="{node["id"]}"]')).to_contain_text('What is alpha?')
            page.wait_for_function("CSS.highlights.get('rtc-branch-marks')?.size === 1")
            selected.click()
            expect(answer.get_by_text('Manual answer', exact=True)).to_be_visible()
            expect(answer.locator('.katex')).to_have_count(1)
            assert not [url for url in network if url.endswith(('/chrome-tabs', '/capture-answer', '/children', '/research/defaults'))]
            exports = page.get_by_role('group', name='Xuất câu trả lời', exact=True)
            expect(exports.get_by_role('link')).to_have_text(['MD', 'DOCX', 'PDF'])
            assert answer.evaluate("el => el.nextElementSibling.classList.contains('answer-actions')")
            page.get_by_role('button', name='Mở rộng câu trả lời', exact=True).click()
            expect(exports.get_by_role('link')).to_have_count(3)
            for label, signature in [('MD', raw.encode('utf-8')), ('DOCX', b'PK'), ('PDF', b'%PDF-')]:
                with page.expect_download() as download:
                    exports.get_by_role('link', name=label, exact=True).click()
                assert download.value.suggested_filename == f'What is alpha_.{label.lower()}'
                file_content = download.value.path().read_bytes()
                assert file_content.startswith(signature)
                if label == 'MD':
                    assert file_content == signature
            page.get_by_role('button', name='Hiện đồ thị', exact=True).click()

            settings.chatgpt_login_status = 'signed_in'
            settings.llm_provider = 'chatgpt'
            settings.save()
            store.save_defaults({'tab_mode': 'new'})
            page.reload()
            tab_button(page, 'Nghiên cứu theo nhánh').click()
            expect(answer.get_by_text('Manual answer', exact=True)).to_be_visible()
            network.clear()
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            expect(dialog.get_by_role('button', name='Gửi câu hỏi bằng AI')).to_be_visible()
            dialog.get_by_role('button', name='Dán câu hỏi và câu trả lời').click()
            expect(dialog.get_by_role('button', name='Lưu node', exact=True)).to_be_disabled()
            assert not [url for url in network if url.endswith(('/chrome-tabs', '/capture-answer', '/children', '/research/defaults'))]
            browser.close()
        print('Manual branch checks passed for SQLite, Markdown, excerpt links, mode choice and all three downloads.')
    finally:
        server.should_exit = True
        thread.join(8)
        fixture.tearDown()


if __name__ == '__main__':
    main()
