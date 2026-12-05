"""Playwright actions for the tab menu in the conversation title."""


def open_tab_menu(page):
    trigger = page.locator('[data-workspace-menu]')
    if trigger.get_attribute('aria-expanded') != 'true':
        trigger.press('Enter')
    return page.locator('.workspace-tab-menu')


def tab_button(page, tab):
    menu = open_tab_menu(page)
    if isinstance(tab, int):
        return menu.locator('[data-workspace-tab]').nth(tab)
    return menu.locator('[data-workspace-tab]').and_(menu.get_by_role('button', name=tab, exact=True))


def toggle_tab_settings(page, label):
    panel = page.get_by_role('dialog', name=label, exact=True)
    if panel.is_visible():
        panel.locator('.job-notification-heading button').click()
    else:
        open_tab_menu(page).get_by_role('button', name=label, exact=True).click()
