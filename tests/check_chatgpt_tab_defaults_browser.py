"""Check saved Chrome tabs on Chat entry and recover missing selections."""
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from test_web_api import WebApiTests
from web_api.server import create_app
from caption import prompt_versions
from caption.settings import Settings


def main():
    fixture = WebApiTests(); fixture.setUp()
    fixture.service.busy = True
    settings = Settings.load(); settings.chatgpt_selected_tab = 'second'
    settings.chatgpt_selected_tab_title = 'Second ChatGPT'
    original_summary_prompt = prompt_versions.list_versions(prompt_versions.SUMMARY_DIR)[-1]
    settings.summary_prompt = original_summary_prompt
    settings.save()
    summary_prompt = prompt_versions.save_new_version('Summarize in bullets', 'Bullets', prompt_versions.SUMMARY_DIR)
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'A parent answer.')
    store = fixture.service.research.store
    store.import_answer(fixture.cid, mid)
    store.save_defaults({'selected_tab': 'deleted-tab'})
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline: raise RuntimeError('Server did not start')
        time.sleep(.05)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1000})
            errors = []; page.on('pageerror', lambda e: errors.append(str(e)))
            available = [{'key':'first', 'title':'First ChatGPT'}, {'key':'second', 'title':'Second ChatGPT'}]
            opened = []; scans = []; sent = []; failure = False
            def tabs(route):
                if route.request.method == 'GET':
                    scans.append(True)
                    route.fulfill(json=available)
                else:
                    if failure:
                        route.fulfill(status=400, json={'detail':'Cannot open Chrome tab'})
                    else:
                        opened.append(route.request.headers.get('x-rtc-tab'))
                        route.fulfill(json={'key':f'created-{len(opened)}', 'title':'New ChatGPT'})
            page.route('**/api/chrome-tabs', tabs)
            def send(route):
                sent.append(route.request.post_data_json)
                route.fulfill(json={'id': 'mock-job', 'status': 'queued'})
            page.route('**/api/conversations/*/jobs', send)
            page.goto(f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}')
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            chat = page.get_by_label('Hỏi đáp · Tab ChatGPT', exact=True)
            expect(chat).to_have_value('second')
            expect(chat.locator('option[value="first"]')).to_have_count(1)
            assert Settings.load().chatgpt_selected_tab == 'second'
            assert len(scans) == 1
            assert not opened
            page.get_by_role('button', name='Tải lại danh sách tab Chrome', exact=True).click()
            expect(chat).to_be_enabled()
            expect(chat).to_have_value('second')
            assert len(scans) == 2
            available.pop()
            page.locator('nav button').nth(0).click()
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(chat).to_have_value('first')
            warning = page.get_by_role('status').filter(has_text='không còn mở')
            expect(warning).to_contain_text('“Second ChatGPT” không còn mở. Đã chọn tab đầu tiên trong danh sách: “First ChatGPT”.')
            assert len(scans) == 3 and not opened and not sent
            page.get_by_label('Hỏi đáp · Mức suy luận', exact=True).select_option('2')
            page.get_by_label('Hỏi đáp · Số dòng bản ghi (0 = tất cả)', exact=True).fill('42')
            page.get_by_role('checkbox', name='Đính kèm bản ghi', exact=True).uncheck()
            page.get_by_role('checkbox', name='Đính kèm lịch sử hỏi đáp', exact=True).check()
            page.get_by_role('checkbox', name='Tự chụp màn hình', exact=True).check()
            page.get_by_role('checkbox', name='Cuộc hội thoại ChatGPT mới', exact=True).check()
            page.wait_for_timeout(1200)  # Bootstrap polling must not override an intentional selection.
            expect(chat).to_have_value('first')
            assert Settings.load().chatgpt_selected_tab == 'second'  # Still a draft.
            page.locator('nav button').nth(0).click()
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(chat).to_have_value('first')
            assert len(scans) == 3  # New-chat mode does not use a saved tab.
            # Sending uses all current draft options, without silently saving them.
            page.locator('.chat-composer textarea').fill('Use these draft options')
            page.get_by_role('button', name='Gửi', exact=True).click()
            page.wait_for_timeout(200)
            assert sent[-1]['selected_tab'] == ''
            assert sent[-1]['power'] == 2 and sent[-1]['max_lines'] == 42
            assert sent[-1]['attach_transcript'] is False
            assert sent[-1]['attach_history'] and sent[-1]['screenshot'] and sent[-1]['new_chat']
            assert Settings.load().chatgpt_selected_tab == 'second'
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            page.get_by_role('button', name='Lưu cài đặt hỏi đáp', exact=True).click()
            expect(page.locator('.toast')).to_contain_text('Đã lưu cài đặt hỏi đáp')
            saved = Settings.load()
            assert saved.chatgpt_selected_tab == 'first' and saved.chatgpt_selected_tab_title == 'First ChatGPT'
            assert saved.chat_chatgpt_power == 2 and saved.chat_max_lines == 42
            assert saved.chat_attach_transcript is False and saved.chat_attach_history is True
            assert saved.chat_screenshot is True and saved.chat_new_chat is True
            assert saved.chat_prompt
            page.reload()
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(chat).to_have_value('first')
            expect(chat.locator('option:checked')).to_have_text('First ChatGPT')
            expect(page.get_by_label('Hỏi đáp · Mức suy luận', exact=True)).to_have_value('2')
            expect(page.get_by_label('Hỏi đáp · Số dòng bản ghi (0 = tất cả)', exact=True)).to_have_value('42')
            expect(page.get_by_role('checkbox', name='Đính kèm bản ghi', exact=True)).not_to_be_checked()
            expect(page.get_by_role('checkbox', name='Cuộc hội thoại ChatGPT mới', exact=True)).to_be_checked()
            assert len(scans) == 3
            # A new local conversation also keeps the saved ChatGPT tab.
            page.get_by_label('Hỏi đáp · Mức suy luận', exact=True).select_option('0')
            page.get_by_label('Hỏi đáp · Số dòng bản ghi (0 = tất cả)', exact=True).fill('99')
            page.get_by_role('button', name='Cuộc hội thoại mới', exact=True).click()
            naming = page.get_by_role('dialog', name='Tạo cuộc hội thoại mới', exact=True)
            naming.get_by_label('Tên cuộc hội thoại', exact=True).fill('Another conversation')
            naming.get_by_role('button', name='Tạo cuộc hội thoại', exact=True).click()
            expect(naming).to_have_count(0)
            expect(page.get_by_role('heading', name='Another conversation', exact=True)).to_be_visible()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(chat).to_have_value('first')
            expect(page.get_by_label('Hỏi đáp · Mức suy luận', exact=True)).to_have_value('2')
            expect(page.get_by_label('Hỏi đáp · Số dòng bản ghi (0 = tất cả)', exact=True)).to_have_value('42')
            assert len(scans) == 3
            # Return to the original conversation, which has a research root.
            page.locator('.conversation-select').filter(has_text='Shared lesson').click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            available.clear()
            page.get_by_role('checkbox', name='Cuộc hội thoại ChatGPT mới', exact=True).uncheck()
            expect(chat).to_have_value('created-1')
            expect(warning).to_contain_text('“First ChatGPT” không còn mở. Đã mở và chọn tab ChatGPT mới “New ChatGPT”.')
            assert opened == [page.locator('html').get_attribute('data-rtc-tab-id')]
            page.wait_for_timeout(1200)
            assert len(opened) == 1  # No automatic rescan loop when Chrome's list lags.
            # Empty list in a new child composer creates and selects exactly one tab.
            page.locator('nav button').nth(2).click()
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            dialog = page.locator('.branch-composer')
            child = dialog.get_by_label('Nghiên cứu theo nhánh · Tab ChatGPT', exact=True)
            expect(child).to_have_value('created-2')
            assert len(opened) == 2
            dialog.get_by_role('button', name='Đóng tạo nhánh', exact=True).click()
            available.extend([{'key':'first', 'title':'First ChatGPT'}, {'key':'second', 'title':'Second ChatGPT'}])
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            expect(child).to_have_value('first')
            assert len(opened) == 2
            dialog.get_by_role('button', name='Đóng tạo nhánh', exact=True).click()
            available.clear(); failure = True
            page.get_by_role('button', name='Tạo nhánh con', exact=True).click()
            expect(dialog.get_by_role('alert')).to_have_text('Cannot open Chrome tab')
            dialog.get_by_label('Câu hỏi nhánh', exact=True).fill('Keep this question')
            expect(dialog.get_by_role('button', name='Xếp hàng 1 nhánh', exact=True)).to_be_disabled()
            failure = False
            dialog.get_by_role('button', name='Tải lại danh sách tab Chrome', exact=True).click()
            expect(child).to_have_value('created-3')
            expect(dialog.get_by_label('Câu hỏi nhánh', exact=True)).to_have_value('Keep this question')
            assert len(opened) == 3
            dialog.get_by_role('button', name='Đóng tạo nhánh', exact=True).click()
            # A first-time Chat with no saved tab still discovers/creates once.
            defaults = Settings.load(); defaults.chatgpt_selected_tab = ''; defaults.chat_new_chat = False; defaults.save()
            page.reload()
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(chat).to_have_value('created-4')
            scan_count = len(scans)
            available.append({'key': 'created-4', 'title': 'New ChatGPT'})
            page.locator('nav button').nth(0).click()
            page.locator('nav button').nth(1).click()
            page.get_by_role('button', name='Cài đặt Hỏi đáp', exact=True).click()
            expect(chat).to_have_value('created-4')
            expect(chat).to_be_enabled()
            assert len(scans) == scan_count + 1 and len(opened) == 4
            page.locator('nav button').nth(1).click()
            expect(chat).to_be_enabled()
            assert len(scans) == scan_count + 2 and len(opened) == 4

            page.get_by_role('button', name='Tóm tắt', exact=True).click()
            page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
            options = page.locator('fieldset.chat-options')
            target = options.get_by_label('Tab ChatGPT để tóm tắt', exact=True)
            target.select_option('created-4')
            power = options.get_by_label('Mức suy luận khi tóm tắt', exact=True)
            lines = options.get_by_label('Số dòng bản ghi để tóm tắt', exact=True)
            power.select_option('2')
            lines.fill('24')
            settings_prompt = options.get_by_label('Mẫu lệnh tóm tắt', exact=True)
            quick_prompt = page.locator('.summary-actions').get_by_label('Mẫu lệnh tóm tắt', exact=True)
            expect(settings_prompt).to_have_value(original_summary_prompt)
            settings_prompt.select_option(summary_prompt)
            options.get_by_label('Đính kèm bản ghi', exact=True).uncheck()
            options.get_by_label('Cuộc hội thoại ChatGPT mới', exact=True).uncheck()
            assert Settings.load().summary_chatgpt_selected_tab == ''
            page.keyboard.press('Escape')
            expect(quick_prompt).to_have_value(summary_prompt)
            previous_requests = len(sent)
            quick_prompt.select_option(original_summary_prompt)
            assert len(sent) == previous_requests
            page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
            expect(settings_prompt).to_have_value(original_summary_prompt)
            page.keyboard.press('Escape')
            quick_prompt.select_option(summary_prompt)
            with page.expect_response('**/jobs'):
                page.get_by_role('button', name='Tạo bản tóm tắt', exact=True).click()
            assert sent[-1] == {'kind': 'summary', 'selected_tab': 'created-4', 'prompt': summary_prompt,
                                'power': 2, 'max_lines': 24, 'attach_transcript': False, 'new_chat': False}
            assert Settings.load().summary_prompt == original_summary_prompt
            page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
            options.get_by_role('button', name='Lưu cài đặt tóm tắt', exact=True).click()
            expect(page.locator('.toast')).to_contain_text('Đã lưu cài đặt tóm tắt')
            saved_summary = Settings.load()
            assert saved_summary.summary_prompt == summary_prompt
            assert saved_summary.summary_chatgpt_selected_tab == 'created-4'
            assert saved_summary.summary_chatgpt_power == 2 and saved_summary.summary_max_lines == 24
            assert not saved_summary.summary_attach_transcript and not saved_summary.summary_new_chat

            power.select_option('0')
            lines.fill('67')
            page.get_by_role('button', name='Cuộc hội thoại mới', exact=True).click()
            naming.get_by_label('Tên cuộc hội thoại', exact=True).fill('Use saved summary settings')
            naming.get_by_role('button', name='Tạo cuộc hội thoại', exact=True).click()
            expect(page.get_by_role('heading', name='Use saved summary settings', exact=True)).to_be_visible()
            page.get_by_role('button', name='Cài đặt Tóm tắt', exact=True).click()
            expect(target).to_have_value('created-4')
            expect(power).to_have_value('2')
            expect(lines).to_have_value('24')

            new_words = page.get_by_role('button', name='Từ vựng', exact=True)
            new_words.click()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            vocab_power = page.get_by_label('Mức suy luận khi giải nghĩa từ', exact=True)
            vocab_new_chat = page.get_by_role('checkbox', name='Cuộc hội thoại ChatGPT mới', exact=True)
            vocab_save_voca = page.get_by_role('checkbox', name='Tự lưu lên Voca', exact=True)
            previous_vocab = Settings.load()
            vocab_power.select_option('1')
            vocab_new_chat.check()
            vocab_save_voca.check()
            page.keyboard.press('Escape')
            page.get_by_role('textbox', name='Từ hoặc cụm từ cần tra').fill('example')
            with page.expect_response('**/jobs'):
                page.get_by_role('button', name='Giải nghĩa từ', exact=True).click()
            assert sent[-1] == {'kind': 'vocab', 'message': 'example', 'power': 1,
                                'new_chat': True, 'save_voca': True}
            draft_settings = Settings.load()
            assert draft_settings.vocab_chatgpt_power == previous_vocab.vocab_chatgpt_power
            assert draft_settings.vocab_new_chat == previous_vocab.vocab_new_chat
            assert draft_settings.vocab_save_voca == previous_vocab.vocab_save_voca
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            page.get_by_role('button', name='Lưu cài đặt từ vựng', exact=True).click()
            expect(page.locator('.toast')).to_contain_text('Đã lưu cài đặt từ vựng')
            saved_vocab = Settings.load()
            assert saved_vocab.vocab_chatgpt_power == 1
            assert saved_vocab.vocab_new_chat and saved_vocab.vocab_save_voca

            vocab_power.select_option('2')
            vocab_new_chat.uncheck()
            vocab_save_voca.uncheck()
            page.get_by_role('button', name='Cuộc hội thoại mới', exact=True).click()
            naming.get_by_label('Tên cuộc hội thoại', exact=True).fill('Use saved vocabulary settings')
            naming.get_by_role('button', name='Tạo cuộc hội thoại', exact=True).click()
            expect(page.get_by_role('heading', name='Use saved vocabulary settings', exact=True)).to_be_visible()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(vocab_power).to_have_value('1')
            expect(vocab_new_chat).to_be_checked()
            expect(vocab_save_voca).to_be_checked()
            page.reload()
            new_words.click()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(vocab_power).to_have_value('1')
            expect(vocab_new_chat).to_be_checked()
            expect(vocab_save_voca).to_be_checked()

            collection = page.get_by_role('combobox', name='Bộ từ Voca', exact=True)
            expect(collection).to_be_disabled()
            settings = Settings.load()
            settings.voca_api_key = 'test-key'
            settings.voca_collection_id = 'global'
            settings.save()
            collection_loads = []

            def list_collections(route):
                collection_loads.append(True)
                route.fulfill(json=[{'id': 'global', 'name': 'Global words', 'role': 'owner'},
                                    {'id': 'lecture', 'name': 'Lecture words', 'parent_id': 'global', 'role': 'editor'}])

            page.route('**/api/voca/collections', list_collections)
            page.reload()
            new_words.click()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(collection.locator('option:checked')).to_contain_text('Global words')
            expect(collection.locator('option[value="voca:lecture"]')).to_contain_text('Lecture words (chia sẻ)')
            with page.expect_response('**/voca-collection'):
                collection.select_option('voca:lecture')
            expect(collection).to_have_value('voca:lecture')
            expect(collection).to_be_enabled()
            page.wait_for_timeout(1100)
            assert len(collection_loads) == 1
            page.get_by_role('button', name='Tải lại danh sách bộ từ Voca', exact=True).click()
            expect(collection.locator('option:checked')).to_contain_text('Lecture words')
            expect(page.get_by_role('button', name='Tải lại danh sách bộ từ Voca', exact=True)).to_be_enabled()
            assert len(collection_loads) == 2

            page.locator('.conversation-select').filter(has_text='Shared lesson').click()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(collection).to_have_value('settings')
            with page.expect_response('**/voca-collection'):
                collection.select_option('default')
            expect(collection).to_have_value('default')
            page.locator('.conversation-select').filter(has_text='Use saved vocabulary settings').click()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(collection).to_have_value('voca:lecture')
            page.reload()
            new_words.click()
            page.get_by_role('button', name='Cài đặt Từ vựng', exact=True).click()
            expect(collection.locator('option:checked')).to_contain_text('Lecture words')

            page.get_by_role('button', name='Cài đặt', exact=True).click()
            modal = page.locator('.modal')
            default_collection = modal.get_by_role('combobox', name='Bộ từ mặc định', exact=True)
            expect(default_collection.locator('option:checked')).to_have_text('Global words')
            expect(default_collection.locator('option[value="settings"]')).to_have_count(0)
            default_collection.select_option('voca:lecture')
            assert Settings.load().voca_collection_id == 'global'
            modal.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            expect(modal).to_have_count(0)
            assert Settings.load().voca_collection_id == 'lecture'
            page.get_by_role('button', name='Cài đặt', exact=True).click()
            expect(default_collection.locator('option:checked')).to_contain_text('Lecture words')
            default_collection.select_option('default')
            modal.get_by_role('button', name='Lưu cài đặt', exact=True).click()
            expect(modal).to_have_count(0)
            assert Settings.load().voca_collection_id == ''
            assert not errors, errors
            browser.close()
            print('Chat tab validation, child defaults, and Chat, Summary and Vocabulary settings passed.')
    finally:
        server.should_exit = True; thread.join(timeout=10); fixture.tearDown()


if __name__ == '__main__':
    main()
