from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sys
from threading import Event, Thread

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, template, *args):
        pass


def skip_to_question(page, target):
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="До запитання")).to_be_focused()
    page.keyboard.press("Enter")
    expect(target).to_be_focused()


def load_recovery(browser):
    for response_status in (503, None):
        requests = []
        retry = Event()

        class RecoveryHandler(QuietHandler):
            def do_GET(self):
                if self.path == "/data.json":
                    requests.append(self.path)
                    if not retry.is_set():
                        if response_status is None:
                            retry.wait(16)
                            self.close_connection = True
                        else:
                            self.send_error(response_status)
                        return
                super().do_GET()

        handler = partial(RecoveryHandler, directory=ROOT / "demo/docs")
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            page = browser.new_page()
            try:
                url = f"http://127.0.0.1:{server.server_port}/"
                page.goto(url, wait_until="domcontentloaded")
                status = page.locator("#result-state")
                announcement = page.get_by_role("status")
                query = page.get_by_label("Запитання", exact=True)
                expect(query).to_be_disabled()
                if response_status is None:
                    expect(announcement).to_contain_text("Завантаження запитань")
                    skip_to_question(page, status)
                    expect(status).to_contain_text("Не вдалося завантажити запитання вчасно", timeout=12_000)
                    expect(status).to_be_focused()
                else:
                    expect(status).to_contain_text("Демо тимчасово недоступне")
                    skip_to_question(page, status)
                expect(status).to_contain_text("Оновіть сторінку")
                expect(announcement).to_have_text(status.inner_text())
                expect(query).to_be_disabled()
                expect(page.locator("#answer")).to_be_hidden()
                expect(page.locator("#topics button")).to_have_count(0)
                if requests != ["/data.json"]:
                    raise ValueError(f"expected one data request, observed {requests!r}")

                retry.set()
                page.reload()
                expect(query).to_be_enabled()
                skip_to_question(page, query)
            finally:
                retry.set()
                page.close()
                server.shutdown()
    print("HTTP load recovery: 503, 8 s deadline, keyboard focus, single request and manual reload")


def smoke(page, url, cards):
    errors, outside = [], []
    publisher = "https://www.nationalacademies.org/read/25303/chapter/"
    publisher_references = {f"{publisher}{chapter}" for chapter in (6, 7, 8, 10)}
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: outside.append(request.url) if not request.url.startswith(url) else None)
    page.goto(url + "#n04-3")
    expect(page.locator("html")).to_have_attribute("data-theme", "camo")
    expect(page.locator("#permalink")).to_have_attribute("href", "#n04-3")
    expect(page.locator("#topics button:visible")).to_have_count(63)
    query = page.get_by_label("Запитання", exact=True)
    skip_to_question(page, query)
    for card in cards:
        query.fill(card["question"])
        query.press("Enter")
        expect(page.locator("#permalink")).to_have_attribute("href", "#" + card["id"])
        expect(page.locator("#answer-title")).to_have_text(card["title"])
        expect(page.locator("#citations li")).to_have_count(len(card["citations"]))
        for index, citation in enumerate(card["citations"]):
            links = page.locator("#citations li").nth(index).locator("a")
            expect(links.first).to_have_attribute("href", citation["url"])
            if citation["url"] in publisher_references:
                chapter = citation["url"].removeprefix(publisher)
                expect(links).to_have_count(2)
                expect(links.nth(1)).to_have_attribute(
                    "href", f"https://uwnxt.nationalacademies.org/read/25303/chapter/{chapter}"
                )
                expect(links.nth(1)).to_have_attribute("target", "_blank")
                expect(links.nth(1)).to_have_attribute("rel", "noopener noreferrer")
            else:
                expect(links).to_have_count(1)
    query.fill(cards[0]["question"].ljust(240) + " сторонній текст")
    query.press("Enter")
    expect(page.locator("#answer")).to_be_hidden()
    expect(page.locator("#result-state")).to_contain_text("Не вдалося однозначно зіставити запит із перевіреною карткою")
    query.fill("Детальніше про автокореляція")
    query.press("Enter")
    expect(page.locator("#related")).to_be_visible()
    expect(page.locator("#answer")).to_be_hidden()
    page.locator("#related-list button").first.click()
    expect(page.locator("#answer")).to_be_visible()
    query.fill("Чому середнє з тренування дає від’ємний R^2?")
    query.press("Enter")
    expect(page.locator("#permalink")).to_have_attribute("href", "#n03-5")
    expect(page.locator("#evidence-state")).to_contain_text("Збіг за змістом")
    expect(page.locator("#answer-title")).to_be_focused()
    expect(page.locator("#answer-title")).to_be_in_viewport(ratio=0.95)
    for number in range(1, 8):
        key = f"n{number:02}"
        page.locator(f"#demo-route button[data-route={key}]").click()
        expect(page.locator("#permalink")).to_have_attribute("href", "#" + key)
    query.fill("позапрограмний артефакт")
    query.press("Enter")
    expect(page.locator("#related")).to_be_hidden()
    expect(page.locator("#answer")).to_be_hidden()
    page.get_by_label("Розділ").select_option("metrology")
    expect(page.locator("#topics button:visible")).to_have_count(9)
    page.get_by_label("Фільтр за словами").fill("квадратні")
    expect(page.locator("#topics button[data-card=n05-1]")).to_be_visible()
    page.locator("#topics button[data-card=n05-1]").click()
    expect(page.locator("#permalink")).to_have_attribute("href", "#n05-1")
    page.go_back()
    expect(page.locator("#answer")).to_be_hidden()
    page.go_forward()
    expect(page.locator("#permalink")).to_have_attribute("href", "#n05-1")
    page.get_by_role("button", name="Скинути").click()
    expect(page.locator("#topics button:visible")).to_have_count(63)
    expect(page.get_by_label("Фільтр за словами")).to_be_focused()
    open_present = page.get_by_role("button", name="Режим показу")
    open_present.click()
    expect(page.locator("body")).to_have_class("presentation")
    expect(page.locator("#question-form")).to_be_hidden()
    expect(page.locator("#present-step")).to_have_text("5 / 7")
    expect(page.locator("#demo-route button[data-route=n05]")).to_have_attribute("aria-current", "step")
    page.keyboard.press("ArrowRight")
    expect(page.locator("#permalink")).to_have_attribute("href", "#n06")
    expect(page.locator("#answer")).to_have_attribute("data-evidence", "PROVISIONAL")
    page.get_by_role("button", name="Далі", exact=True).click()
    expect(page.locator("#permalink")).to_have_attribute("href", "#n07")
    expect(page.get_by_role("button", name="Далі", exact=True)).to_be_disabled()
    page.keyboard.press("ArrowRight")
    expect(page.locator("#permalink")).to_have_attribute("href", "#n07")
    page.keyboard.press("ArrowLeft")
    expect(page.locator("#permalink")).to_have_attribute("href", "#n06")
    page.keyboard.press("Escape")
    expect(page.locator("#question-form")).to_be_visible()
    expect(open_present).to_be_focused()
    expect(page.locator("#permalink")).to_have_attribute("href", "#n06")
    theme = page.get_by_role("button", name="Камуфляж")
    expect(theme).to_have_attribute("aria-pressed", "true")
    theme.focus()
    page.keyboard.press("Space")
    expect(theme).to_have_attribute("aria-pressed", "false")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.locator("#answer-boundary")).to_be_visible()
    expect(page.locator("#citations a").first).to_be_visible()
    page.reload()
    expect(theme).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#permalink")).to_have_attribute("href", "#n06")
    theme.click()
    expect(theme).to_have_attribute("aria-pressed", "true")
    expect(page.locator("html")).to_have_attribute("data-theme", "camo")
    if errors or outside:
        raise ValueError({"page_errors": errors, "unexpected_requests": outside})
    if not page.evaluate("document.documentElement.scrollWidth <= innerWidth"):
        raise ValueError("horizontal overflow")


def main():
    offline = Path(sys.argv[1]).resolve().as_uri()
    cards = json.loads((ROOT / "demo/docs/data.json").read_text())["cards"]
    handler = partial(QuietHandler, directory=ROOT / "demo/docs")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as pw:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            browser = pw.chromium.launch(executable_path=shutil.which("google-chrome"))
            for mode, url, width in [("HTTP", f"http://127.0.0.1:{server.server_port}/", 1440),
                                     ("offline", offline, 390)]:
                page = browser.new_page(viewport={"width": width, "height": 940})
                smoke(page, url, cards)
                print(f"{mode}: 63/63 cards, abstention, filters, history, keyboard presentation and theme, no extra requests")
                page.close()
            load_recovery(browser)
            browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
