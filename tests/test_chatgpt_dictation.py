"""Real browser controls with simulated live text; never use a physical microphone."""
import tempfile
import threading
import unittest
from difflib import SequenceMatcher
from pathlib import Path
from unittest.mock import Mock, patch

from caption import chatgpt, chatgpt_dictation as dictation, paths
from caption.chatgpt_branch import _tab_snapshot
from caption.dictation_text import DictationText, REVISION_WINDOW


HTML = r'''<button data-testid="profile-button">Profile</button>
<form onsubmit="event.preventDefault(); window.report('SEND')">
<div id="prompt-textarea" contenteditable="true"></div>
<div id="controls"><button type="button" aria-label="Dictate" onclick="begin()">Mic</button></div>
<button type="submit" data-testid="send-button" aria-label="Send">Send</button>
<button type="button" aria-label="Start Voice" onclick="window.report('VOICE')">Voice</button>
</form><script>
function begin() {
  window.report('start');
  controls.innerHTML = '<button type="button" aria-label="Cancel" onclick="window.report(\'cancel\')">X</button><button type="button" aria-label="Stop dictation" onclick="finish()">Stop</button>';
}
function finish() {
  window.report('stop');
  controls.innerHTML = '<button type="button" aria-label="Dictate" onclick="begin()">Mic</button>';
}
</script>'''


class DictationTextTests(unittest.TestCase):
    def test_pending_revisions_are_replaced_and_final_is_never_duplicated(self):
        stream = DictationText()
        self.assertEqual(stream.update('We need won', 0), ([], 'We need won'))
        self.assertEqual(stream.update('We need one.', .2), ([], 'We need one.'))
        self.assertEqual(stream.update('We need one. Next', 1.1), (['We need one.'], 'Next'))
        self.assertEqual(stream.update('We need one. Next word', 1.2), ([], 'Next word'))
        self.assertEqual(stream.update('We need one. Next word', 3), (['Next word'], ''))
        self.assertEqual(stream.update('We need one. Next word', 5, flush=True), ([], ''))

    def test_repeated_real_speech_is_retained_and_existing_draft_is_not_new_speech(self):
        stream = DictationText('Old draft')
        self.assertEqual(stream.update('Old draft Yes.', 1, flush=True), (['Yes.'], ''))
        self.assertEqual(stream.update('Old draft Yes. Yes.', 2, flush=True), (['Yes.'], ''))

    def test_revision_before_committed_boundary_does_not_replay_prefix(self):
        stream = DictationText()
        stream.update('Hello world.', 0, flush=True)
        self.assertEqual(stream.update('Hello World. New words', 1, flush=True), (['New words'], ''))

    def test_revised_punctuation_preserves_added_speech_in_long_recording(self):
        prefix = 'We are discussing this topic. ' * 1000
        stream = DictationText(prefix + 'I can see it.')
        self.assertEqual(stream.update(prefix + 'I can see it, and here is more.', 1),
                         ([], 'and here is more.'))
        self.assertEqual(stream.update(prefix + 'I can see it, and here is more. Next', 2),
                         (['and here is more.'], 'Next'))
        self.assertEqual(stream.update('', 3, flush=True), (['Next'], ''))

    def test_long_revision_compares_only_near_boundary_and_keeps_pending_words(self):
        prefix = ' '.join(f'Segment {i}.' for i in range(3000))
        stream = DictationText(prefix + ' I see 100.')
        stream.update(prefix + ' I see 100. Still', 0)
        revised = 'Earlier correction. ' + prefix + ' I see 101. Still listening.'
        with patch('caption.dictation_text.SequenceMatcher', wraps=SequenceMatcher) as matcher:
            self.assertEqual(stream.update(revised, 1, flush=True), (['Still listening.'], ''))
            _, before, after = matcher.call_args.args
            self.assertLessEqual(len(before), REVISION_WINDOW)
            self.assertLessEqual(len(after), 2 * REVISION_WINDOW)

    def test_empty_snapshot_flushes_cached_tail_and_replaced_buffer_can_continue(self):
        stream = DictationText()
        stream.update('Last words', 0)
        self.assertEqual(stream.update('', .2, flush=True), (['Last words'], ''))
        self.assertEqual(stream.update('Completely different', .3, flush=True), (['Completely different'], ''))

    def test_continuous_speech_reaches_database_without_stopping_microphone(self):
        stream = DictationText()
        stream.update('First.', 0)
        stream.update('First. Second.', .3)
        stream.update('First. Second. Third.', .6)
        self.assertEqual(stream.update('First. Second. Third. Fourth.', .9), (['First.'], 'Second. Third. Fourth.'))

    def test_unpunctuated_and_non_latin_text(self):
        stream = DictationText()
        words = ' '.join(f'word{i}' for i in range(50))
        stream.update(words, 0)
        completed, tail = stream.update(words + ' new', 1)
        self.assertEqual(' '.join([*completed, tail]), words + ' new')
        self.assertTrue(completed)
        stream = DictationText()
        stream.update('こんにちは。次', 0)
        self.assertEqual(stream.update('こんにちは。次の文', 1), (['こんにちは。'], '次の文'))
        self.assertEqual(stream.update('こんにちは。次の文', 2, flush=True), (['次の文'], ''))


class DictationBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.p = sync_playwright().start()
        cls.browser = cls.p.chromium.launch(channel='chrome', headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.p.stop()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.context = self.browser.new_context(); self.addCleanup(self.context.close)
        self.context.route('https://chatgpt.com/**', lambda r: r.fulfill(body=HTML, content_type='text/html'))
        self.events, self.actions, self.created = [], [], []
        self.reader = dictation.ChatGPTDictationReader(self.events.append)
        def new_page(_):
            self.assertFalse(self.created, 'A capture session must use only one tab')
            page = self.context.new_page(); self.created.append(page)
            page.expose_function('report', lambda action: self.actions.append(action))
            return page
        for context in (patch.object(paths, 'CACHE_DIR', Path(self.temp.name)),
                        patch.object(chatgpt, '_open_background_tab', side_effect=new_page)):
            context.start(); self.addCleanup(context.stop)

    def open_and_begin(self):
        page = self.reader._open_page(self.browser)
        self.reader._begin(page, self.browser)
        return page

    def test_live_text_and_corrections_are_read_without_stopping_or_clearing_editor(self):
        page = self.open_and_begin()
        page.evaluate('''() => {
            const editor = document.querySelector('#prompt-textarea');
            editor.innerText = 'This is rong';
            setTimeout(() => editor.innerText = 'This is right.', 250);
            setTimeout(() => editor.innerText = 'This is right. More words', 500);
        }''')
        timer = threading.Timer(1.5, self.reader.stop); timer.start()
        try:
            self.reader._monitor()
            self.assertEqual(self.actions, ['start'])
            self.assertEqual(page.locator('#prompt-textarea').inner_text(), 'This is right. More words')
            self.assertTrue(any(e.kind == 'partial' and e.text == 'This is rong' for e in self.events))
            self.assertIn('This is right.', [e.text for e in self.events if e.kind == 'final'])
        finally:
            timer.cancel(); self.reader._cleanup()
        self.assertEqual(self.actions, ['start', 'stop'])
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], ['This is right.', 'More words'])
        self.assertEqual(len(self.created), 1)
        self.assertTrue(page.is_closed())

    def test_pause_flushes_pending_words_exactly_once(self):
        page = self.open_and_begin()
        page.locator('#prompt-textarea').fill('Unfinished words')
        self.reader._read_live()
        self.assertEqual([e.text for e in self.events if e.kind == 'partial'], ['Unfinished words'])
        self.reader.stop(); self.reader._cleanup(); self.reader._cleanup()
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], ['Unfinished words'])
        self.assertEqual(self.actions, ['start', 'stop'])

    def test_editor_replacement_and_read_timeout_recover_on_same_recording(self):
        from playwright.sync_api import TimeoutError

        page = self.open_and_begin()
        page.locator('#prompt-textarea').fill('First')
        self.reader._read_live()
        page.locator('#prompt-textarea').evaluate('el => el.remove()')
        failed = Mock()
        failed.evaluate_all.side_effect = TimeoutError('temporary editor timeout')
        editor = chatgpt._visible(page, chatgpt.COMPOSER)
        polls = []

        def next_poll(_):
            polls.append(1)
            if len(polls) == 2:
                page.evaluate("""() => document.querySelector('form').insertAdjacentHTML(
                    'afterbegin', '<div id="prompt-textarea" contenteditable="true">First part. More words</div>')""")
            if len(polls) >= 3:
                self.reader.stop()

        with patch.object(chatgpt, '_visible', side_effect=[failed, editor, editor]), \
             patch.object(self.reader._stop, 'wait', side_effect=next_poll), \
             self.assertLogs('caption.chatgpt_dictation', level='INFO'):
            self.reader._monitor()
        self.assertEqual(self.reader.partial, 'First part. More words')
        self.assertEqual(self.events[-1].text, dictation.LISTENING)
        self.reader._cleanup()
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], ['First part. More words'])
        self.assertEqual(self.actions, ['start', 'stop'])

    def test_missing_editor_is_bounded_and_flushes_last_observed_words(self):
        page = self.open_and_begin()
        page.locator('#prompt-textarea').fill('Last words')
        self.reader._read_live()
        page.locator('#prompt-textarea').evaluate('el => el.remove()')
        with patch.object(dictation, 'EDITOR_RECOVERY_SECONDS', 0), \
             self.assertLogs('caption.chatgpt_dictation', level='WARNING'), \
             self.assertRaisesRegex(chatgpt.ChatGPTError, 'Không đọc được'):
            self.reader._monitor()
        self.reader._cleanup()
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], ['Last words'])
        self.assertEqual(self.actions, ['start', 'stop'])

    def test_pause_during_browser_timeout_saves_cached_text_once(self):
        from playwright.sync_api import TimeoutError

        page = self.open_and_begin()
        page.locator('#prompt-textarea').fill('Before timeout')
        self.reader._read_live()
        self.reader.stop()
        editor = Mock()
        editor.evaluate_all.side_effect = TimeoutError('editor timeout')
        with patch.object(self.reader, '_button', side_effect=TimeoutError('stop timeout')), \
             patch.object(chatgpt, '_visible', return_value=editor), \
             self.assertLogs('caption.chatgpt_dictation', level='WARNING'):
            self.reader._cleanup()
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], ['Before timeout'])
        self.assertTrue(page.is_closed())

    def test_closed_tab_keeps_last_observed_words(self):
        page = self.open_and_begin()
        page.locator('#prompt-textarea').fill('Last observed words')
        self.reader._read_live(); page.close()
        with self.assertRaises(chatgpt.ChatGPTError):
            self.reader._monitor()
        self.reader._cleanup()
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], ['Last observed words'])

    def test_existing_draft_is_cleared_before_recording_without_touching_other_tabs(self):
        page = self.reader._open_page(self.browser)
        ordinary = self.context.new_page()
        ordinary.goto('https://chatgpt.com/c/ordinary')
        ordinary.locator('#prompt-textarea').fill('Keep my question')
        page.locator('#prompt-textarea').fill('Existing draft')
        self.reader._begin(page, self.browser)
        self.assertEqual(self.actions, ['start'])
        self.assertEqual(page.locator('#prompt-textarea').inner_text().strip(), '')
        page.locator('#prompt-textarea').fill('New microphone text')
        self.reader._read_live()
        self.reader.shutdown(); self.reader._cleanup()
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], ['New microphone text'])
        self.assertEqual(ordinary.locator('#prompt-textarea').inner_text(), 'Keep my question')
        self.assertFalse(ordinary.is_closed())

    def test_late_hydrated_draft_is_removed_before_microphone_starts(self):
        page = self.reader._open_page(self.browser)
        page.evaluate('''() => {
            const editor = document.querySelector('#prompt-textarea');
            const originalBegin = begin;
            window.begin = () => { window.textAtStart = editor.innerText; originalBegin(); };
            setTimeout(() => {
                editor.innerText = 'Transcript restored after initial render';
                window.draftRestored = true;
            }, 450);
        }''')
        self.reader._begin(page, self.browser)
        self.assertTrue(page.evaluate('window.draftRestored'))
        self.assertEqual(page.evaluate('window.textAtStart').strip(), '')
        self.assertEqual(self.actions, ['start'])
        self.reader.shutdown(); self.reader._cleanup()
        self.assertEqual([e.text for e in self.events if e.kind == 'final'], [])

    def test_finished_recording_draft_is_cleared_after_transcript_is_saved(self):
        page = self.open_and_begin()
        stored_before_clear = []
        page.expose_function('cleared', lambda: stored_before_clear.append(
            [e.text for e in self.events if e.kind == 'final']))
        page.evaluate('''() => {
            const editor = document.querySelector('#prompt-textarea');
            editor.addEventListener('input', () => {
                localStorage.setItem('test-draft', editor.innerText);
                if (!editor.innerText.trim()) window.cleared();
            });
        }''')
        page.locator('#prompt-textarea').fill('Final microphone words')
        self.reader.stop(); self.reader._cleanup()
        self.assertEqual(stored_before_clear, [['Final microphone words']])
        next_page = self.context.new_page()
        next_page.goto('https://chatgpt.com/')
        self.assertEqual(next_page.evaluate("localStorage.getItem('test-draft')").strip(), '')
        self.assertEqual(self.actions, ['start', 'stop'])

    def test_failed_transcript_save_does_not_clear_recording_draft(self):
        page = self.open_and_begin()
        page.evaluate('''() => document.querySelector('#prompt-textarea').addEventListener('input', e => {
            localStorage.setItem('test-draft', e.target.innerText);
        })''')
        page.locator('#prompt-textarea').fill('Unsaved words')
        self.reader._emit = lambda event: False if event.kind == 'final' else None
        self.reader.shutdown()
        with self.assertRaisesRegex(chatgpt.ChatGPTError, 'database'):
            self.reader._cleanup()
        next_page = self.context.new_page()
        next_page.goto('https://chatgpt.com/')
        self.assertEqual(next_page.evaluate("localStorage.getItem('test-draft')"), 'Unsaved words')

    def test_unowned_composer_is_never_cleared_or_recorded(self):
        page = self.reader._open_page(self.browser)
        page.locator('#prompt-textarea').fill('User draft')
        page.evaluate("window.name = 'ordinary-chat'")
        with self.assertRaisesRegex(chatgpt.ChatGPTError, 'tab thu âm riêng'):
            self.reader._begin(page, self.browser)
        self.assertEqual(page.locator('#prompt-textarea').inner_text(), 'User draft')
        self.assertEqual(self.actions, [])

    def test_reserved_tab_cannot_receive_questions_or_be_detected_as_a_new_branch(self):
        page = self.reader._open_page(self.browser)
        key = page.evaluate('window.name')
        ordinary = self.context.new_page(); ordinary.goto('https://chatgpt.com/c/ordinary')
        ordinary.evaluate('(key) => window.name = key', chatgpt.CHAT_TAB_PREFIX + 'normal')
        page.bring_to_front()
        with self.assertRaises(chatgpt.ChatGPTError):
            chatgpt._selected_chatgpt_tab(self.browser, key)
        with self.assertRaises(chatgpt.ChatGPTError):
            chatgpt._dedicated_tab(self.browser, key)
        self.assertIs(chatgpt._current_chatgpt_tab(self.browser)[0], ordinary)
        self.assertEqual([v['page'] for v in _tab_snapshot(self.browser).values()], [ordinary])
        fake = Mock(); fake.chromium.connect_over_cdp.return_value = self.browser
        with patch('playwright.sync_api.sync_playwright') as factory:
            factory.return_value.__enter__.return_value = fake
            self.assertEqual([t.key for t in chatgpt.list_chrome_chatgpt_tabs()], [chatgpt.CHAT_TAB_PREFIX + 'normal'])
        self.reader._cleanup(); self.assertFalse(ordinary.is_closed())

    def test_stop_before_start_never_opens_microphone(self):
        self.reader.stop()
        with self.assertRaises(dictation.Interrupted):
            self.reader._capture(self.browser)
        self.assertEqual(self.created, [])

    def test_disabled_dictate_waits_until_enabled(self):
        page = self.reader._open_page(self.browser)
        page.evaluate('''() => {const b=document.querySelector('[aria-label="Dictate"]');
            b.disabled=true; setTimeout(()=>b.disabled=false, 2500);}''')
        self.reader._begin(page, self.browser)
        self.assertEqual(self.actions, ['start'])
        self.reader.shutdown(); self.reader._cleanup()

    def test_disabled_timeout_is_friendly_and_pause_interrupts_wait(self):
        page = self.reader._open_page(self.browser)
        page.locator('[aria-label="Dictate"]').evaluate('b => b.disabled=true')
        with patch.object(dictation, 'START_READY_TIMEOUT', .2), self.assertRaisesRegex(chatgpt.ChatGPTError, 'chưa sẵn sàng'):
            self.reader._begin(page, self.browser)
        timer = threading.Timer(.2, self.reader.stop); timer.start()
        try:
            with self.assertRaises(dictation.Interrupted):
                self.reader._begin(page, self.browser)
        finally:
            timer.cancel(); self.reader._cleanup()
        self.assertEqual(self.actions, [])

    def test_browser_error_details_are_logged_not_shown(self):
        from playwright.sync_api import TimeoutError
        fake = Mock(); fake.chromium.connect_over_cdp.return_value = self.browser
        with patch('playwright.sync_api.sync_playwright') as factory, \
             patch.object(self.reader, '_capture', side_effect=TimeoutError('Locator.click: internal selector')):
            factory.return_value.__enter__.return_value = fake
            with self.assertLogs('caption.chatgpt_dictation', level='ERROR') as logged:
                self.reader._run()
        message, = [e.text for e in self.events if e.kind == 'error']
        self.assertNotIn('internal selector', message)
        self.assertIn('internal selector', '\n'.join(logged.output))
        self.assertEqual(self.events[-1].kind, 'stopped')


if __name__ == '__main__':
    unittest.main()
