"""Capture the desktop for Chat or the visible answer pane for research."""
import base64
import ctypes
import time
import uuid
from PIL import ImageGrab
from caption.screenshot import save


ANSWER_CLIP = '''({origin, tabId, nodeId}) => {
    if (location.origin !== origin || document.documentElement.dataset.rtcTabId !== tabId) return null;
    const answer = document.querySelector('.research-answer');
    const reader = answer?.closest('.research-reading');
    if (!reader || answer.dataset.researchNode !== nodeId || document.querySelector('.modal-backdrop, .research-context-menu')) return null;
    const bounds = answer.getBoundingClientRect();
    const frame = reader.getBoundingClientRect();
    const viewport = window.visualViewport;
    const left = Math.ceil(Math.max(viewport.offsetLeft, bounds.left, frame.left + reader.clientLeft));
    const top = Math.ceil(Math.max(viewport.offsetTop, bounds.top, frame.top + reader.clientTop));
    const right = Math.floor(Math.min(viewport.offsetLeft + viewport.width, bounds.right,
        frame.left + reader.clientLeft + reader.clientWidth));
    const bottom = Math.floor(Math.min(viewport.offsetTop + viewport.height, bounds.bottom,
        frame.top + reader.clientTop + reader.clientHeight));
    if (right <= left || bottom <= top) return null;
    return {x: left + scrollX, y: top + scrollY, width: right - left, height: bottom - top, scale: 1};
}'''


def capture_research_answer(folder, origin, tab_id, node_id):
    """Take a screenshot from the matching app document without scrolling it."""
    from playwright.sync_api import Error, sync_playwright
    from caption.chatgpt import CDP_URL

    if not tab_id or len(tab_id) > 100:
        raise ValueError('Không xác định được tab ứng dụng để chụp ảnh.')
    target = dict(origin=origin, tabId=tab_id, nodeId=node_id)
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.connect_over_cdp(CDP_URL, timeout=2500)
        except Error as exc:
            raise ValueError('Hãy mở ứng dụng trên Chrome 9222 để chụp câu trả lời.') from exc
        for context in browser.contexts:
            for page in context.pages:
                if not page.url.startswith(origin + '/'):
                    continue
                try:
                    clip = page.evaluate(ANSWER_CLIP, target)
                    if not clip:
                        continue
                    session = context.new_cdp_session(page)
                    try:
                        result = session.send('Page.captureScreenshot', {
                            'format': 'png', 'clip': clip, 'captureBeyondViewport': False,
                        })
                    finally:
                        session.detach()
                    if page.evaluate(ANSWER_CLIP, target) != clip:
                        continue
                except Error:
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f'node-cha-{uuid.uuid4().hex[:10]}.png'
                path.write_bytes(base64.b64decode(result['data']))
                return path
    raise ValueError('Không tìm thấy vùng câu trả lời đang hiển thị trên tab ứng dụng.')


def capture(folder):
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    hwnd = user32.GetForegroundWindow()
    title, class_name = ctypes.create_unicode_buffer(512), ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, title, len(title))
    user32.GetClassNameW(hwnd, class_name, len(class_name))
    hide = class_name.value == 'Chrome_WidgetWin_1' and 'Real-time Caption' in title.value
    try:
        if hide:
            user32.ShowWindow(hwnd, 6)
            time.sleep(.25)
        return save(ImageGrab.grab(), folder)
    finally:
        if hide:
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
