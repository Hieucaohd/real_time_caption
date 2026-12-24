"""Exercise the local formula editor without sending requests to a model."""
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


def exercise(page, url, cid):
    errors = []
    requests = []
    page.set_default_timeout(5000)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append(request.url))
    page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {
        value: {writeText: async value => {window.copied = value}}
    })""")
    page.route('**/api/chrome-tabs', lambda route: route.fulfill(json=[]))
    page.goto(url)
    popup = page.locator('.formula-dialog')
    field = popup.locator('math-field')
    latex = popup.locator('textarea')

    def click(name):
        popup.get_by_role('button', name=name, exact=True).click()

    def insert(container, source):
        container.locator('.formula-trigger').click()
        expect(field).to_be_visible()
        latex.fill(source)
        click('Chèn vào chat')

    tab_button(page, 'Hỏi đáp').click()
    expect(page.locator('.user-text .katex')).to_have_count(2)
    chat = page.locator('.chat-composer:visible')
    area = chat.locator(':scope > textarea')
    area.fill('A ___ B')
    area.evaluate('el => el.setSelectionRange(2, 5)')
    assert not any('/mathlive' in u for u in requests)
    chat.locator('.formula-trigger').click()
    expect(field).to_be_visible()
    click('Phân số')
    expect(popup.get_by_role('button', name='Chèn vào chat')).to_be_disabled()
    page.keyboard.type('1')
    page.keyboard.press('Tab')
    page.keyboard.type('2')
    expect(latex).to_have_value(r'\frac12')
    click('Sao chép Markdown')
    assert page.evaluate('window.copied') == r'$\frac12$'
    click('Chèn vào chat')
    expect(area).to_be_focused()
    expect(area).to_have_value(r'A $\frac12$ B')
    assert area.evaluate('el => el.selectionStart') == len(r'A $\frac12$')
    area.evaluate('el => el.setSelectionRange(5, 5)')
    chat.locator('.formula-trigger').click()
    expect(field).to_be_visible()
    expect(latex).to_have_value(r'\frac12')
    latex.fill('x^2')
    assert field.evaluate('el => el.value') in ('x^2', 'x^{2}')
    click('Dòng riêng')
    click('Cập nhật công thức')
    expect(area).to_have_value('A $$x^2$$ B')
    chat.locator('.formula-trigger').click()
    expect(field).to_be_visible()
    click('Gần đây')
    popup.locator('.formula-palette button').first.click()
    expect(latex).to_have_value('x^2')
    latex.fill('')
    click('Ma trận')
    click('Ma trận 2 × 2')
    for digit in '1234':
        if digit != '1':
            page.keyboard.press('Tab')
        page.keyboard.type(digit)
    expect(popup.get_by_role('button', name='Chèn vào chat')).to_be_enabled()
    assert ''.join(c for c in latex.input_value() if c.isdigit()) == '1234', latex.input_value()
    latex.select_text()
    latex.evaluate(r"""el => {
        const clipboardData = new DataTransfer();
        clipboardData.setData('text/plain', '$$\\sqrt{a+b}$$');
        el.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, clipboardData}));
    }""")
    expect(latex).to_have_value(r'\sqrt{a+b}')
    expect(popup.get_by_role('button', name='Dòng riêng')).to_have_attribute('aria-pressed', 'true')
    page.keyboard.press('Escape')
    expect(popup).to_have_count(0)
    expect(area).to_have_value('A $$x^2$$ B')
    tab_button(page, 'Hỏi đáp trực tiếp').click()
    insert(chat, r'\alpha')
    expect(area).to_have_value(r'$\alpha$')
    tab_button(page, 'Nghiên cứu theo nhánh').click()
    expect(page.locator('.research-question h3 .katex')).to_have_count(2)
    child = page.get_by_role('button', name='Tạo nhánh con', exact=True)
    child.click()
    page.get_by_role('button', name='Gửi câu hỏi bằng AI').click()
    insert(page.locator('.branch-composer'), 't')
    expect(page.get_by_label('Câu hỏi nhánh', exact=True)).to_have_value('$t$')
    page.reload()
    tab_button(page, 'Nghiên cứu theo nhánh').click()
    child.click()
    page.get_by_role('button', name='Dán câu hỏi và câu trả lời').click()
    for name in ['Câu hỏi', 'Câu trả lời']:
        box = page.get_by_role('textbox', name=name, exact=True)
        insert(box.locator('..'), 'n')
        expect(box).to_have_value('$n$')
    page.goto(url + '/?realtime_popup=' + cid)
    page.set_viewport_size({'width': 560, 'height': 425})
    page.locator('.reading-composer-trigger').click()
    insert(chat, 'a+b')
    expect(area).to_be_focused()
    expect(area).to_have_value('$a+b$')
    settings = Settings.load()
    settings.web_language = 'en'
    settings.save()
    page.reload()
    page.locator('.reading-composer-trigger').click()
    chat.get_by_role('button', name='Equation editor', exact=True).click()
    expect(field).to_be_visible()
    page.evaluate("document.documentElement.dataset.theme = 'light'")
    click('Recent')
    popup.locator('.formula-palette button').first.click()
    expect(latex).to_have_value('a+b')
    click('Insert into chat')
    expect(area).to_have_value('$a+b$')
    assert not [u for u in requests if u.startswith('https://')]
    assert not any(u.endswith(('/chat', '/ask', '/children', '/manual-child')) for u in requests)
    assert not errors, errors


def main():
    fixture = WebApiTests()
    fixture.setUp()
    settings = Settings.load()
    settings.web_language = 'vi'
    settings.llm_provider = 'ollama'
    settings.ollama_base_url = 'http://127.0.0.1:11434/v1'
    settings.ollama_model = 'test-model'
    settings.ollama_setup_complete = True
    settings.save()
    fixture.service.store.add_message(fixture.cid, 'user', 'You', 'Try $x$ and $$x^2$$')
    mid = fixture.service.store.add_message(fixture.cid, 'bot', 'ChatGPT', 'Answer')
    fixture.service.research.store.import_answer(fixture.cid, mid)
    server = uvicorn.Server(uvicorn.Config(create_app(fixture.service), host='127.0.0.1', port=0, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() >= deadline:
                raise RuntimeError('Test server did not start')
            time.sleep(.05)
        url = f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}'
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page()
            exercise(page, url, fixture.cid)
            browser.close()
        print('Formula editor browser checks passed.')
    finally:
        server.should_exit = True
        thread.join(8)
        fixture.tearDown()


if __name__ == '__main__':
    main()
