"""Render custom release defaults without contacting ChatGPT or recording audio."""
from pathlib import Path
import json
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_release_defaults import ReleaseDefaultsTests
from caption import settings
from web_api.server import create_app


def main():
    fixture = ReleaseDefaultsTests()
    fixture.setUp()
    fixture.document['web'].update(initial_tab='realtime', theme='dark', research_show_hidden=True, research_view='answer')
    fixture.document['settings'].update(transcript_export_max_lines=42, ollama_base_url='http://ollama.test:11434')
    fixture.service.store.save_llm_tab(fixture.cid, 'research', {'provider': 'ollama', 'model': ''})
    fixture.document['research']['batch_questions'] = True
    saved = json.loads(settings.SETTINGS_PATH.read_text(encoding='utf-8'))
    for key in ('transcript_export_max_lines', 'ollama_base_url'):
        saved.pop(key, None)
    settings.SETTINGS_PATH.write_text(json.dumps(saved), encoding='utf-8')
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'A research answer')
    fixture.service.research.store.import_answer(fixture.cid, mid)
    fixture.document['realtime_chat'].update(interval=45, chat_auto_scroll=False, summary_auto_scroll=True,
                                            power=0, reply_power=-1, summary_power=2,
                                            actions_template_name='Gợi ý cho cuộc họp', summary_template_name='Tóm tắt quyết định')
    fixture.document['realtime_popup']['font_size'] = 9
    fixture.write()
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() > deadline:
                raise RuntimeError('Test server did not start')
            time.sleep(.05)
        base = f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}'
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base)
            panel = page.locator('.realtime-chat')
            expect(panel).to_be_visible()
            expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
            page.get_by_role('button', name='Cài đặt Hỏi đáp trực tiếp', exact=True).click()
            expect(page.get_by_label('Tự cuộn hỏi đáp', exact=True)).not_to_be_checked()
            expect(page.get_by_label('Tự cuộn Tóm tắt', exact=True)).to_be_checked()
            expect(page.get_by_label('Chu kỳ hỏi đáp trực tiếp', exact=True)).to_have_value('45')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Gợi ý', exact=True)).to_have_value('0')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Trả lời', exact=True)).to_have_value('-1')
            expect(page.get_by_label('Hỏi đáp trực tiếp · Mức suy luận · Tóm tắt', exact=True)).to_have_value('2')
            for label, name in [('Gợi ý hành động', 'Gợi ý cho cuộc họp'), ('Tóm tắt', 'Tóm tắt quyết định')]:
                prompt = page.get_by_label('Mẫu lệnh ' + label, exact=True)
                expect(prompt.locator('option:checked')).to_have_text(name)
            page.get_by_role('button', name='Bản ghi', exact=True).click()
            page.get_by_role('button', name='Cài đặt Bản ghi', exact=True).click()
            expect(page.get_by_title('Tải N dòng cuối (0 = tất cả)')).to_have_value('42')
            page.wait_for_timeout(1500)
            expect(panel).to_have_count(0)
            page.get_by_role('button', name='Nghiên cứu theo nhánh', exact=True).click()
            page.get_by_role('button', name='Cài đặt Nghiên cứu theo nhánh', exact=True).click()
            expect(page.get_by_role('checkbox', name='Hiện nút đã ẩn', exact=False)).to_be_checked()
            expect(page.locator('.research-body')).to_have_class('research-body full-reader')
            page.get_by_role('button', name='Cài đặt Nghiên cứu theo nhánh', exact=True).click()
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            expect(page.get_by_label('Tạo nhiều nhánh: mỗi dòng là một câu hỏi')).to_be_checked()
            expect(page.get_by_role('button', name='Mở tab ChatGPT mới', exact=True)).to_have_count(0)
            page.goto(base + '/?realtime_popup=' + fixture.cid)
            page.get_by_role('button', name='Hiển thị cửa sổ nổi', exact=True).click()
            expect(page.get_by_label('Cỡ chữ cửa sổ nổi', exact=True)).to_have_value('9')
            expect(page.locator('.realtime-popup')).to_have_css('--rt-popup-font-size', '9px')
            expect(page.get_by_label('Tự cuộn hỏi đáp', exact=True)).not_to_be_checked()
            expect(page.get_by_label('Tự cuộn Tóm tắt', exact=True)).to_be_checked()
            assert not errors, errors
            browser.close()
        print('Custom release defaults reach main UI and popup; polling preserves user navigation.')
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        fixture.tearDown()


if __name__ == '__main__':
    main()
