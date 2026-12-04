"""The web app uses the same topmost, draggable Windows overlay as desktop."""
import json
import queue
import sys
import threading
import time
import tkinter as tk
import urllib.request
from dataclasses import asdict

from caption.overlay import CaptionOverlay
from caption.settings import Settings


VIETNAMESE_LABELS = {
    'Transcript popup': 'Cửa sổ bản ghi nổi',
    'Transparent (text only)': 'Nền trong suốt (chỉ hiện chữ)',
    'Show live translation': 'Hiện bản dịch trực tiếp',
    'Click-through (unlock from main window)': 'Cho phép bấm xuyên qua (mở khóa ở cửa sổ chính)',
    'Bigger text': 'Tăng cỡ chữ',
    'Smaller text': 'Giảm cỡ chữ',
    'Wider': 'Tăng chiều rộng',
    'Narrower': 'Giảm chiều rộng',
    'Hide overlay': 'Ẩn cửa sổ nổi',
    'Waiting for translation…': 'Đang chờ bản dịch…',
    'Enable Auto translate in the Translation tab': 'Bật Tự động dịch trong tab Bản dịch',
    **{f"{n} {'line' if n == 1 else 'lines'}": f'{n} dòng' for n in range(1, 5)},
}


def main(url=None, parent_pid=None):
    url = url or sys.argv[1]
    root = tk.Tk()
    root.withdraw()
    settings = Settings.load()
    overlay = CaptionOverlay(root, settings, clear_after=None)
    overlay.on_hidden = root.destroy
    show_translation = tk.BooleanVar(master=root, value=settings.overlay_show_translation)
    translated, translation_enabled = '', settings.translation_enabled

    def draw_translation():
        enabled = settings.overlay_show_translation
        message = label('Waiting for translation…' if translation_enabled
                        else 'Enable Auto translate in the Translation tab')
        overlay.set_translation((translated or message) if enabled else '', visible=enabled)

    def toggle_translation():
        settings.overlay_show_translation = show_translation.get()
        settings.save()
        draw_translation()

    overlay.menu.insert_checkbutton(1, label='Show live translation', variable=show_translation,
                                    command=toggle_translation)
    menu_labels = {i: overlay.menu.entrycget(i, 'label')
                   for i in range(overlay.menu.index('end') + 1) if overlay.menu.type(i) != 'separator'}

    def label(text):
        return VIETNAMESE_LABELS.get(text, text) if settings.web_language == 'vi' else text

    def localize():
        overlay.win.title(label('Transcript popup'))
        for i, text in menu_labels.items():
            overlay.menu.entryconfigure(i, label=label(text))

    localize()
    draw_translation()
    overlay.show()
    events, stop = queue.Queue(maxsize=2), threading.Event()

    def poll():
        while not stop.wait(.3):
            if parent_pid:
                from caption.shared_access import process_alive
                if not process_alive(parent_pid):
                    stop.set()
                    break
            try:
                with urllib.request.urlopen(url.rstrip('/') + '/api/capture/state', timeout=2) as response:
                    data = json.load(response)
                if not events.full():
                    events.put(data)
            except OSError:
                stop.set()

    threading.Thread(target=poll, daemon=True).start()
    def wait_close():
        sys.stdin.read()
        stop.set()
    if sys.stdin is not None:
        threading.Thread(target=wait_close, daemon=True).start()
    last, partial, checked, capture_session = -1, '', 0, None
    def tick():
        nonlocal last, partial, checked, capture_session, translated, translation_enabled
        if stop.is_set():
            root.destroy()
            return
        try:
            while True:
                state = events.get_nowait()
                session = (state['capture']['source'], state['capture']['conversation_id'])
                if session != capture_session:
                    capture_session = session
                    overlay.clear()
                    partial = ''
                if state['final_revision'] != last:
                    last = state['final_revision']
                    if state['last_final']:
                        overlay.add_final(state['last_final'])
                if state['capture']['partial'] != partial:
                    partial = state['capture']['partial']
                    overlay.set_partial(partial)
                translated = state.get('popup_translation', '')
                translation_enabled = state.get('translation_enabled', translation_enabled)
        except queue.Empty:
            pass
        if time.monotonic() - checked >= 1:
            checked = time.monotonic()
            # Merge locally dragged/resized overlay changes, then apply web settings.
            if asdict(settings) != getattr(settings, '_baseline', {}):
                settings.save()
            latest = Settings.load()
            language_changed = latest.web_language != settings.web_language
            changed = False
            for key, value in asdict(latest).items():
                if key.startswith('overlay_') and key != 'overlay_show_translation' and getattr(settings, key) != value:
                    changed = True
                setattr(settings, key, value)
            settings._baseline = asdict(latest)
            if language_changed:
                localize()
            if changed:
                overlay.font.configure(size=settings.overlay_font_size)
                overlay.transparent_var.set(settings.overlay_transparent)
                overlay._apply_mode()
                overlay._apply_geometry()
            show_translation.set(settings.overlay_show_translation)
        draw_translation()
        overlay.tick()
        root.after(100, tick)
    tick()
    try:
        root.mainloop()
    finally:
        stop.set()
        settings.save()


if __name__ == '__main__':
    main()
