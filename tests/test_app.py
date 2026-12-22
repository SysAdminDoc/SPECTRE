"""Headless browser tests for index.html, opened from disk with every outside request blocked.

    py -3.13 -m pip install pytest playwright
    py -3.13 -m playwright install chromium
    py -3.13 -m pytest tests
"""
import pathlib

import pytest
from playwright.sync_api import sync_playwright

INDEX = pathlib.Path(__file__).resolve().parent.parent / "index.html"
URL = INDEX.as_uri()


@pytest.fixture(scope="session")
def playwright():
    with sync_playwright() as pw:
        yield pw


@pytest.fixture(scope="session")
def browser(playwright):
    b = playwright.chromium.launch(headless=True)
    yield b
    b.close()


class App:
    """One fresh page on index.html, plus what it asked the network for and any script error it threw."""

    def __init__(self, browser, url=URL, init=None, **options):
        self.context = browser.new_context(accept_downloads=True, **options)
        self.requests = []
        self.errors = []
        if init:
            self.context.add_init_script(init)
        self.context.route("**/*", self._route)
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.goto(url)

    def _route(self, route):
        if route.request.url.startswith("file:"):
            route.continue_()
        else:
            self.requests.append(route.request)
            route.fulfill(body="<p>ok</p>", content_type="text/html")

    def fill(self, **fields):
        for field, value in fields.items():
            # Set directly: some fields sit in panels that start closed.
            self.page.evaluate(
                "([id, v]) => { const e = document.getElementById(id); e.value = v;"
                " e.dispatchEvent(new Event('input', { bubbles: true })); }",
                [field, value],
            )

    def search(self, **fields):
        self.fill(**fields)
        self.page.evaluate("runSearch()")
        self.settle()
        return self

    def settle(self):
        self.page.wait_for_timeout(450)

    def urls(self):
        return {l["name"]: l["url"] for l in self.page.evaluate("state.generatedLinks")}

    def toasts(self):
        return self.page.locator(".toast").all_inner_texts()


@pytest.fixture
def app(browser):
    opened = []

    def start(**options):
        a = App(browser, **options)
        opened.append(a)
        return a

    yield start
    for a in opened:
        a.context.close()


# Sources


def test_the_hijacked_breach_checker_is_gone(app):
    a = app().search(qEmail="dana@example.com")
    assert "Have I Been Pwned" in a.urls()
    assert "HaveIBeenSold" not in a.page.content()
    assert "haveibeensold" not in INDEX.read_text(encoding="utf-8").lower()
