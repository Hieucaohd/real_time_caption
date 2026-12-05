"""Vocabulary composer and saved history using an isolated conversation database."""
from workspace_navigation import tab_button
import json
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import expect, sync_playwright

from caption import vocab
from caption.settings import Settings
from test_web_api import WebApiTests
from web_api.server import create_app


def main():
    fixture = WebApiTests()
    fixture.setUp()
    try:
        profile = Settings.load()
        profile.web_language = 'vi'
        profile.vocab_save_voca = False
        profile.save()
        store, cid = fixture.service.store, fixture.cid
        store.add_message(cid, 'bot', 'Vocabulary', json.dumps([{'word': 'density', 'translation': 'mật độ'}]), kind='vocab')
        store.add_message(cid, 'bot', 'Vocabulary · saved to Voca',
                          json.dumps([{'word': 'density', 'translation': 'mật độ', 'voca_status': 'created'}]), kind='vocab')
        transcript = '[12:00:00] The lecture uses leverage. The mixture is homogeneous.\n'
        fixture.service.transcript_for(cid).path.write_text(transcript, encoding='utf-8')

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
            with patch('web_api.service.llm.ask', side_effect=[
                '[{"word":"leverage","translation":"đòn bẩy"}]',
                '[{"word":"homogeneous","translation":"đồng nhất"}]',
            ]) as ask, patch('web_api.service.vocab.find_context', wraps=vocab.find_context) as find_context, sync_playwright() as p:
                browser = p.chromium.launch(channel='chrome', headless=True)
                page = browser.new_page(viewport={'width': 1280, 'height': 900})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base)
                tab_button(page, 'Từ vựng').click()
                word = page.get_by_role('textbox', name='Từ hoặc cụm từ cần tra')
                sentence = page.get_by_role('textbox', name='Câu ví dụ (không bắt buộc)')
                actions = page.locator('.vocab-actions')
                open_voca = actions.get_by_role('link', name='Mở Voca ↗', exact=True)
                save_voca = actions.get_by_role('button', name='Lưu lên Voca', exact=True)
                export_button = actions.locator('summary')
                export_list = actions.locator('.vocab-export-list')
                scroll = page.locator('.vocab-cards')
                cards = page.locator('.vocab-card')
                expect(word).to_have_attribute('type', 'text')
                expect(sentence).to_have_attribute('type', 'text')
                expect(cards).to_have_count(1)
                expect(cards.first).to_contain_text('Voca: created')
                expect(page.locator('.workspace .panel-toolbar')).to_have_count(0)
                expect(open_voca).to_have_attribute('target', '_blank')
                expect(save_voca).to_be_visible()
                for theme in ('light', 'dark'):
                    page.evaluate('theme => { document.documentElement.dataset.theme = theme; }', theme)
                    for control in (open_voca, save_voca, export_button):
                        expect(control).to_have_css('background-color', 'rgb(20, 92, 70)')
                        expect(control).to_have_css('color', 'rgb(255, 255, 255)')
                expect(export_list).to_be_hidden()
                export_button.click()
                expect(export_list.get_by_role('link', name='MD', exact=True).first).to_be_visible()
                export_button.click()
                assert scroll.bounding_box()['y'] == page.locator('.workspace').bounding_box()['y']
                assert scroll.bounding_box()['y'] <= actions.bounding_box()['y'] < scroll.bounding_box()['y'] + 16
                assert word.bounding_box()['y'] > cards.first.bounding_box()['y']

                example = 'We can leverage our experience.'
                word.fill('leverage')
                sentence.fill(example)
                sentence.press('Enter')
                expect(cards.locator('h3')).to_have_text(['density', 'leverage'])
                expect(word).to_have_value('')
                expect(sentence).to_have_value('')
                expect(cards.last.locator('blockquote')).to_have_text(example)
                find_context.assert_not_called()
                assert example in ask.call_args.args[2]
                assert 'The lecture uses leverage.' not in ask.call_args.args[2]

                word.fill('homogeneous')
                page.get_by_role('button', name='Giải nghĩa từ', exact=True).click()
                expect(cards.locator('h3')).to_have_text(['density', 'leverage', 'homogeneous'])
                expect(cards.last.locator('blockquote')).to_have_text('The mixture is homogeneous.')
                find_context.assert_called_once_with(fixture.service.transcript_for(cid).path, 'homogeneous')
                batches = [json.loads(message.content) for message in store.messages(cid)
                           if message.role == 'bot' and message.kind == 'vocab']
                assert batches[-2][0]['sentence'] == example
                assert batches[-1][0]['time'] == '12:00:00'

                page.reload()
                tab_button(page, 'Từ vựng').click()
                expect(cards.locator('h3')).to_have_text(['density', 'leverage', 'homogeneous'])
                expect(page.get_by_text(example, exact=True)).to_be_visible()
                page.set_viewport_size({'width': 600, 'height': 760})
                expect(word).to_be_in_viewport(ratio=1)
                expect(sentence).to_be_in_viewport(ratio=1)
                page.set_viewport_size({'width': 390, 'height': 450})
                for control in (open_voca, save_voca, export_button):
                    expect(control).to_be_in_viewport(ratio=1)
                    expect(control.locator('span')).to_be_hidden()
                before = actions.bounding_box()
                assert scroll.evaluate('el => { el.scrollTop = el.scrollHeight; return el.scrollTop; }') > 0
                assert actions.bounding_box() == before
                export_button.click()
                expect(export_list).to_be_in_viewport(ratio=1)
                expect(export_list.get_by_role('link', name='MD', exact=True).first).to_be_visible()
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(10)
    finally:
        fixture.tearDown()
    print('Vocabulary composer, manual context, transcript fallback, and persistent cards passed.')


if __name__ == '__main__':
    main()
