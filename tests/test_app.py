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
        self.context = browser.new_context(**{"permissions": ["clipboard-read", "clipboard-write"], **options})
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


def test_the_page_shows_how_many_sources_it_really_has(app):
    a = app()
    real = a.page.evaluate("Object.values(toolsDB).flatMap(c => c.tools).length")
    assert f"Powered by {real} OSINT sources" in a.page.locator(".landing-footer").inner_text()
    assert f"query {real} OSINT sources" in a.page.locator("#emptyState").text_content()
    a.page.get_by_text("About", exact=True).click()
    assert f"on {real} open-source intelligence sites" in a.page.locator(".modal").inner_text()


def test_every_source_entry_is_usable(app):
    tools = app().page.evaluate("Object.entries(toolsDB).flatMap(([id, c]) => c.tools.map(t => ({ id, ...t })))")
    fields = {"firstName", "lastName", "username", "email", "phone", "city", "state", "streetAddress", "zip", "country",
              "company", "domain", "ip", "imageUrl", "vin", "licensePlate", "cryptoAddress"}
    assert [t["name"] for t in tools if t["badge"] not in ("free", "freemium", "paid", "cli")] == []
    assert [t["name"] for t in tools if not set(t["fields"]) <= fields] == []
    assert [t["name"] for t in tools if not t["url"].startswith(("https://", "http://"))] == []
    assert len({(t["id"], t["name"]) for t in tools}) == len(tools)


# What leaves the browser


def test_loading_searching_and_exporting_contact_nobody(app):
    a = app().search(qFirst="John", qLast="Smith")
    for theme in ("light", "hacker", "dark"):
        a.page.locator("#themeSelectResults").select_option(theme)
        assert a.page.locator("html").get_attribute("data-theme") == theme
    with a.page.expect_download() as download:
        a.page.evaluate("exportAs('json')")
    assert "john-smith" in pathlib.Path(download.value.path()).read_text(encoding="utf-8")
    assert [r.url for r in a.requests] == []
    assert a.errors == []


def test_opened_sites_are_not_told_where_the_visitor_came_from(browser):
    context = browser.new_context()
    seen = []

    def answer(route):
        if route.request.url.startswith("https://spectre.example/"):
            route.fulfill(body=INDEX.read_text(encoding="utf-8"), content_type="text/html")
        else:
            seen.append(route.request)
            route.fulfill(body="ok", content_type="text/html")

    context.route("**/*", answer)
    page = context.new_page()
    page.goto("https://spectre.example/#email=dana@example.com")
    page.locator("#resultsPage .tool-name").first.click()
    page.get_by_role("button", name="Open All").click()
    page.wait_for_timeout(500)
    assert len(seen) > 5
    assert [r.url for r in seen if "referer" in r.all_headers()] == []
    context.close()


# Starting a search


def start_from_main_box(a, text, how):
    a.page.locator("#mainSearchInput").fill(text)
    if how == "Enter":
        a.page.locator("#mainSearchInput").press("Enter")
    else:
        a.page.get_by_role("button", name=how).click()
    a.settle()


def test_enter_search_and_lucky_all_read_the_main_box(app):
    results = {}
    for how in ("Enter", "Search OSINT", "I'm Feeling Lucky"):
        a = app()
        start_from_main_box(a, "John Smith", how)
        results[how] = a.urls()
    assert results["Enter"]["FastPeopleSearch"].endswith("/name/john-smith")
    assert results["Enter"] == results["Search OSINT"] == results["I'm Feeling Lucky"]


def test_new_text_in_the_main_box_replaces_what_the_old_text_filled_in(app):
    a = app()
    a.page.locator("#mainSearchInput").fill("dana@example.com")
    a.page.locator("#mainSearchInput").fill("John Smith")
    assert a.page.input_value("#qEmail") == ""
    assert a.page.input_value("#qFirst") == "John"
    # A field corrected by hand wins over the box it was filled from.
    a.page.locator("#qFirst").fill("Jane")
    a.page.get_by_role("button", name="Search OSINT").click()
    a.settle()
    assert a.urls()["FastPeopleSearch"].endswith("/name/jane-smith")


@pytest.mark.parametrize("how", ["Enter", "Search OSINT", "I'm Feeling Lucky"])
def test_an_empty_search_stays_put_and_says_why(app, how):
    a = app()
    assert a.page.input_value("#qCountry") == "US"
    start_from_main_box(a, "  ", how)
    assert any("Enter at least one parameter" in t for t in a.toasts())
    assert a.page.locator("#landingPage").is_visible()
    assert not a.page.locator("#resultsPage").is_visible()


# Links into the page


def test_a_link_fills_in_the_search_and_runs_it(app):
    a = app(url=URL + "#first=Dana&last=Whitfield&state=FL")
    a.settle()
    assert a.urls()["USPhonebook"] == "https://www.usphonebook.com/dana-whitfield/FL"


def test_a_second_link_starts_from_empty_fields(app):
    a = app(url=URL + "#first=Dana&last=Whitfield&state=FL")
    a.settle()
    a.page.evaluate("location.hash = '#phone=3055550142'")
    a.settle()
    v = a.page.evaluate("getInputValues()")
    assert (v["firstName"], v["lastName"], v["state"]) == ("", "", "")
    assert v["phone"] == "3055550142"
    assert v["country"] == "US"
    assert "USPhonebook" not in a.urls()
    assert "USPhonebook Phone" in a.urls()


def test_a_link_with_no_known_field_changes_nothing(app):
    a = app(url=URL + "#first=Dana&last=Whitfield")
    a.settle()
    before = a.urls()
    a.page.evaluate("location.hash = '#colour=red&phone='")
    a.settle()
    assert a.urls() == before


# When the browser blocks storage or the clipboard


def test_the_page_works_with_storage_blocked(app):
    block = "Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('denied', 'SecurityError'); } });"
    a = app(url=URL + "#phone=3055550142", init=block)
    a.settle()
    assert a.page.locator("html").get_attribute("data-theme") == "dark"
    assert "USPhonebook Phone" in a.urls()
    a.page.locator("#themeSelectResults").select_option("light")
    a.page.evaluate("showSettingsModal()")
    assert a.page.locator("html").get_attribute("data-theme") == "light"
    assert a.page.input_value("#setTheme") == "light"
    assert a.errors == []


def test_copy_puts_the_links_on_the_clipboard(app):
    a = app().search(qPhone="3055550142")
    a.page.get_by_role("button", name="Copy", exact=False).filter(has_text="Copy").first.click()
    a.settle()
    assert "https://www.usphonebook.com/305-555-0142" in a.page.evaluate("navigator.clipboard.readText()")
    assert any("Copied" in t for t in a.toasts())


def test_a_refused_copy_says_so_and_shows_the_text(app):
    a = app(permissions=[], init="navigator.clipboard.writeText = () => Promise.reject(new DOMException('no', 'NotAllowedError'));")
    a.search(qPhone="3055550142")
    a.page.evaluate("copyAllLinks()")
    a.settle()
    assert any("blocked" in t for t in a.toasts())
    assert not any("Copied" in t for t in a.toasts())
    assert "https://www.usphonebook.com/305-555-0142" in a.page.evaluate("getSelection().toString()")
    assert a.errors == []


# Fields on both pages

EVERY_FIELD = {
    "qFirst": "Dana", "qLast": "de la Cruz", "qUsername": "Dana_W", "qEmail": "Dana@example.com", "qPhone": "(305) 555-0142",
    "qCity": "Port Charlotte", "qState": "FL", "qDomain": "example.com", "qIP": "192.0.2.7", "qCompany": "AT&T Corp",
    "qStreet": "123 Main St", "qZip": "33952", "qCountry": "US", "qImageUrl": "https://example.com/a.jpg?x=1&y=2",
    "qVIN": "1HGBH41JXMN109186", "qPlate": "ABC1234", "qCrypto": "0x" + "ab" * 20,
}


def test_every_field_survives_the_trip_to_results_and_back(app):
    a = app()
    assert {i.get_attribute("id") for i in a.page.locator("#quickFields input, #advancedPanel input").all()} == set(EVERY_FIELD)
    a.search(**EVERY_FIELD)
    a.page.evaluate("goHome()")
    assert {k: a.page.input_value("#" + k) for k in EVERY_FIELD} == EVERY_FIELD
    assert a.errors == []


def test_an_image_search_survives_a_filter_change(app):
    a = app().search(qImageUrl="https://example.com/a.jpg")
    before = a.urls()
    assert "TinEye" in before
    a.page.evaluate("setFilter('all')")
    assert set(before) <= set(a.urls())


def test_zip_and_plate_reach_sources(app):
    a = app()
    a.page.evaluate("setFilter('all')")
    a.search(qFirst="John", qLast="Smith", qStreet="123 Main St", qZip="33952", qPlate="abc1234")
    assert a.urls()["TruePeopleSearch+ZIP"].endswith("name=john%20smith&citystatezip=33952")
    assert "123%20Main%20St" in a.urls()["Google Maps"] and "33952" in a.urls()["Google Maps"]
    assert "FindByPlate" in a.page.locator("#resultsGrid").inner_text()


def test_no_control_throws_an_error(app):
    a = app().search(qFirst="John", qLast="Smith")
    for page in ("#resultsPage", "#landingPage"):
        if page == "#landingPage":
            a.page.evaluate("goHome()")
        controls = a.page.locator(f"{page} button, {page} [onclick]")
        for i in range(controls.count()):
            # Clicked from script, since some sit in closed menus and some clicks hide the next control.
            a.page.evaluate("([p, i]) => document.querySelectorAll(`${p} button, ${p} [onclick]`)[i]?.closest('[hidden]') ||"
                            " document.querySelectorAll(`${p} button, ${p} [onclick]`)[i]?.click()", [page, i])
    a.settle()
    assert a.errors == []


def test_extra_fields_used_by_a_search_are_showing_on_the_results_page(app):
    a = app().search(qVIN="1HGBH41JXMN109186")
    assert a.page.locator("#vin").is_visible()
    assert not app().search(qUsername="dana_w").page.locator("#vin").is_visible()


# Open All


@pytest.fixture(scope="session")
def blocking_browser(playwright):
    # Playwright turns the popup blocker off, and the small headless build has none, so ask for the full one.
    b = playwright.chromium.launch(channel="chromium", headless=True, ignore_default_args=["--disable-popup-blocking"])
    yield b
    b.close()


def test_open_all_counts_blocked_tabs_and_opens_the_rest_one_per_click(blocking_browser):
    a = App(blocking_browser)
    try:
        a.search(qPhone="3055550142")
        total = len(a.urls())
        a.page.get_by_role("button", name="Open All").click()
        a.settle()
        assert len(a.context.pages) - 1 == 1
        notice = a.page.locator("#openNotice")
        assert f"Opened 1 of {total}" in notice.inner_text()
        assert "allow pop-ups" in notice.inner_text().lower()
        for opened in (2, 3):
            a.page.get_by_role("button", name="Open next").click()
            a.settle()
            assert len(a.context.pages) - 1 == opened
            assert f"Opened {opened} of {total}" in notice.inner_text()
        assert len({p.url for p in a.context.pages}) == 4
    finally:
        a.context.close()


def test_open_all_opens_everything_when_popups_are_allowed(app):
    a = app().search(qPhone="3055550142")
    a.page.get_by_role("button", name="Open All").click()
    a.settle()
    tabs = a.context.pages[1:]
    assert sorted(t.url.rstrip("/") for t in tabs) == sorted(u.rstrip("/") for u in a.urls().values())
    assert all(t.evaluate("window.opener") is None for t in tabs)
    assert not a.page.locator("#openNotice").is_visible()


def test_the_open_all_notice_goes_away_with_the_search_it_was_about(blocking_browser):
    a = App(blocking_browser)
    try:
        a.search(qPhone="3055550142")
        a.page.get_by_role("button", name="Open All").click()
        assert a.page.locator("#openNotice").is_visible()
        a.search(phone="", username="dana_w")
        assert not a.page.locator("#openNotice").is_visible()
    finally:
        a.context.close()


# Building addresses


@pytest.mark.parametrize(
    "fields, source, expected",
    [
        ({"qCompany": "AT&T Corp #1"}, "SEC EDGAR", "company=AT%26T%20Corp%20%231&"),
        ({"qCompany": "AT&T Corp #1"}, "LinkedIn Company", "https://www.linkedin.com/company/AT%26T-Corp-%231/"),
        ({"qEmail": "a+b@example.com"}, "Have I Been Pwned", "https://haveibeenpwned.com/account/a%2Bb%40example.com"),
        ({"qFirst": "Maria", "qLast": "de la Cruz"}, "FastPeopleSearch", "/name/maria-de-la-cruz"),
        ({"qFirst": "Maria", "qLast": "de la Cruz"}, "Google Exact", "%22maria+de%20la%20cruz%22"),
        ({"qFirst": "Pat", "qLast": "O'Brien"}, "FastPeopleSearch", "/name/pat-o'brien"),
        ({"qFirst": "José", "qLast": "Díaz"}, "FastPeopleSearch", "/name/jos%C3%A9-d%C3%ADaz"),
        ({"qFirst": "Ann", "qLast": "$&x"}, "FastPeopleSearch", "/name/ann-%24%26x"),
        ({"qUsername": "dana_w"}, "Cash App", "https://cash.app/$dana_w"),
        ({"qImageUrl": "https://example.com/a b.jpg?x=1&y=2"}, "TinEye",
         "url=https%3A%2F%2Fexample.com%2Fa%20b.jpg%3Fx%3D1%26y%3D2"),
        ({"qImageUrl": "https://example.com/a.jpg"}, "ImgOps", "https://imgops.com/start?url=https%3A%2F%2Fexample.com%2Fa.jpg"),
    ],
)
def test_typed_values_reach_the_source_whole(app, fields, source, expected):
    a = app()
    a.page.evaluate("setFilter('all')")
    assert expected in a.search(**fields).urls()[source]


def test_every_placeholder_is_a_field_the_page_fills_in(app):
    a = app()
    unknown = a.page.evaluate(
        """() => { const keys = Object.keys(getInputValues()); return Object.values(toolsDB).flatMap(c => c.tools)
            .filter(t => [...t.url.matchAll(/\\{([^}|]*)[^}]*\\}/g)].some(m => !keys.includes(m[1]))).map(t => t.name); }"""
    )
    assert unknown == []
