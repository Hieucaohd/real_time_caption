import io
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_web_api as fixtures
from caption.settings import Settings
from caption.transcriber import Event


class PopupProcess:
    def __init__(self):
        self.stdin = io.BytesIO()
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout):
        self.returncode = 0
        return 0


class PopupApiTests(unittest.TestCase):
    setUp = fixtures.WebApiTests.setUp
    tearDown = fixtures.WebApiTests.tearDown
    post = fixtures.WebApiTests.post

    def source(self, value):
        return self.client.patch('/api/settings', headers=self.headers, json={'web_capture_source': value})

    def test_windows_popup_works_signed_out_and_toggle_state_tracks_close(self):
        with patch('web_api.server.subprocess.Popen', side_effect=lambda *a, **k: PopupProcess()) as spawn:
            self.source('windows')
            settings = Settings.load()
            settings.chatgpt_login_status = 'signed_out'
            settings.save()
            self.assertEqual(self.client.post('/api/overlay').status_code, 403)
            spawn.assert_not_called()
            self.assertTrue(self.post('/api/overlay').json()['visible'])
            self.assertTrue(self.client.get('/api/bootstrap').json()['overlay_visible'])
            process = self.service.overlay_process
            self.assertFalse(self.post('/api/overlay').json()['visible'])
            self.assertTrue(process.stdin.closed)
            self.assertFalse(self.client.get('/api/bootstrap').json()['overlay_visible'])
            self.assertTrue(self.post('/api/overlay').json()['visible'])
            self.assertEqual(spawn.call_count, 2)
            self.service.overlay_process.returncode = 0  # User closes the native popup.
            self.assertFalse(self.client.get('/api/bootstrap').json()['overlay_visible'])

    def test_switching_back_to_windows_keeps_popup_open_and_clears_chatgpt_content(self):
        with patch('web_api.server.subprocess.Popen', return_value=PopupProcess()):
            self.capture_with_translation('google_web', 'chatgpt')
            self.post('/api/overlay')
            process = self.service.overlay_process
            self.client.patch('/api/settings', headers=self.headers, json={'overlay_show_translation': True})
            session = self.service.google_capture
            config = self.service.translation_config(self.cid)
            self.service.on_caption(Event('final', 'Dictation transcript.'))
            self.service.translations.append_google(self.cid, config, 'Dictation transcript.', 'Dictation translation.', session.key)
            with patch.object(self.service.worker, 'sync_google'):
                self.post('/api/capture/pause')
            state_url = '/api/capture/state'
            self.assertEqual(self.client.get(state_url).json()['popup_translation'], 'Dictation translation.')
            self.assertEqual(self.source('windows').status_code, 200)
            self.assertFalse(process.stdin.closed)
            current = self.client.get(state_url).json()
            self.assertEqual(current['capture']['source'], 'windows')
            self.assertEqual(current['last_final'], '')
            self.assertEqual(current['popup_translation'], '')
            self.assertTrue(self.service.state()['overlay_visible'])

    def capture_with_translation(self, engine, source='windows'):
        response = self.client.patch('/api/settings', headers=self.headers, json={
            'web_capture_source': source, 'translation_engine': engine, 'translation_enabled': True})
        self.assertEqual(response.status_code, 200, response.text)
        with patch('web_api.service.chatgpt_dictation.ChatGPTDictationReader',
                   side_effect=lambda emit, *args: fixtures.FakeReader(emit)):
            response = self.post(f'/api/conversations/{self.cid}/capture')
        self.assertEqual(response.status_code, 200, response.text)

    def test_google_popup_only_shows_the_current_session_and_language_pair(self):
        self.capture_with_translation('google_web')
        session = self.service.google_capture
        config = self.service.translation_config(self.cid)
        store = self.service.translations
        store.append_google(self.cid, config, 'Older source', 'Older translation', 'previous-session')
        store.append_google(self.cid, replace(config, target='fr'), 'Source', 'Another language', session.key)
        store.append_google(self.cid, config, 'Source', 'Current translation', session.key)
        state_url = '/api/capture/state'
        self.assertEqual(self.client.get(state_url).json()['popup_translation'], '')
        self.client.patch('/api/settings', headers=self.headers, json={'overlay_show_translation': True})
        state = self.client.get(state_url).json()
        self.assertEqual(state['capture']['source'], 'windows')
        self.assertEqual(state['popup_translation'], 'Current translation')
        store.append_google(self.cid, config, 'Source plus new words', 'Updated translation', session.key)
        self.assertEqual(self.client.get(state_url).json()['popup_translation'], 'Updated translation')
        self.post('/api/capture/pause')

    def test_popup_prefers_chrome_preview_to_finalized_translation(self):
        settings = Settings.load()
        settings.translation_engine = 'chrome'
        settings.overlay_show_translation = True
        settings.save()
        config = self.service.translation_config(self.cid)
        store = self.service.translations
        previous = store.line(self.cid, 'previous:0', 'earlier', 'Older source')
        store.finish(store.begin(previous, config), 'done', 'Older translation')
        self.capture_with_translation('chrome')
        state_url = '/api/capture/state'
        self.assertEqual(self.client.get(state_url).json()['popup_translation'], '')
        line = store.line(self.cid, 'current:0', 'now', 'Current source')
        store.finish(store.begin(line, config), 'done', 'Final translation')
        self.assertEqual(self.client.get(state_url).json()['popup_translation'], 'Final translation')
        self.service.translation_preview = 'Live translation'
        self.assertEqual(self.client.get(state_url).json()['popup_translation'], 'Live translation')
        self.client.patch('/api/settings', headers=self.headers, json={'translation_enabled': False})
        self.assertEqual(self.client.get(state_url).json()['popup_translation'], '')
        self.post('/api/capture/pause')


@unittest.skipUnless(os.name == 'nt', 'Windows overlay test')
class NativePopupTests(unittest.TestCase):
    def test_popup_remains_topmost_without_taking_focus_from_another_window(self):
        import ctypes
        import tkinter as tk
        from caption.overlay import CaptionOverlay, _user32, GWL_EXSTYLE, WS_EX_NOACTIVATE
        root = tk.Tk(); root.withdraw()
        previous = _user32.GetForegroundWindow()
        other = None
        try:
            overlay = CaptionOverlay(root, Settings(overlay_width=480, overlay_x=20, overlay_y=20), clear_after=None)
            overlay.show(); overlay.add_final('Saved transcript'); overlay.set_partial('Live words')
            height = overlay.win.winfo_height()
            overlay.set_translation('Bản dịch đang cập nhật', visible=True)
            root.update_idletasks()
            rows = {overlay.canvas.itemcget(item, 'text').strip(): overlay.canvas.coords(item)[1]
                    for item in overlay.canvas.find_all() if overlay.canvas.type(item) == 'text'}
            self.assertGreater(rows['Bản dịch đang cập nhật'], rows['Saved transcript'])
            self.assertGreater(overlay.win.winfo_height(), height)
            other = tk.Toplevel(root); other.title('Popup verification'); other.geometry('480x120+20+20')
            root.update(); other.lift(); other.focus_force(); root.update()
            foreground = _user32.GetForegroundWindow()
            hwnd = overlay._hwnd()
            with patch('caption.overlay.time.monotonic', return_value=overlay._last_update + 60):
                overlay.tick()
            root.update()
            style = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            self.assertTrue(style & 0x8, 'WS_EX_TOPMOST must remain set')
            self.assertTrue(style & WS_EX_NOACTIVATE)
            self.assertEqual(_user32.GetForegroundWindow(), foreground, 'Raising popup must not steal keyboard focus')
            self.assertTrue(overlay.win.winfo_viewable())
            self.assertEqual(overlay._committed, 'Saved transcript')
            self.assertEqual(overlay._partial, 'Live words')
            overlay.set_translation('', visible=False)
            root.update_idletasks()
            self.assertEqual(overlay.win.winfo_height(), height)
        finally:
            # Restore the previous app only if focus is still on our test window.
            if other and other.winfo_exists() and _user32.GetForegroundWindow() == int(other.wm_frame(), 16):
                _user32.SetForegroundWindow(ctypes.c_void_p(previous))
            root.destroy()
            # Collect Tk menu/variable cycles on the thread that owns Tcl, before
            # the API tests start their worker threads.
            del overlay, other, root
            import gc
            gc.collect()


if __name__ == '__main__':
    unittest.main()
