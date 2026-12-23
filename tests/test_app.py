"""Headless browser tests for index.html, opened from disk with every outside request blocked.

    py -3.13 -m pip install pytest playwright
    py -3.13 -m playwright install chromium
    py -3.13 -m pytest tests
"""
import csv
import datetime
import io
import json
import pathlib
import re
from urllib.parse import parse_qs, urlsplit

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


def wait_until(page, expression):
    """Playwright's wait_for_function can't be used here: it needs eval, which the page's security policy forbids."""
    for _ in range(600):
        if page.evaluate(expression):
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"Never true: {expression}")


# A message is gone after three seconds, which a busy computer can take to get to the next line of a test.
KEEP_TOASTS = """window.toastsShown = [];
    new MutationObserver(changes => changes.forEach(c => c.addedNodes.forEach(n => {
        if (n.classList?.contains('toast')) window.toastsShown.push(n.textContent);
    }))).observe(document, { childList: true, subtree: true });"""


class App:
    """One fresh page on index.html, plus what it asked the network for and any script error it threw."""

    def __init__(self, browser, url=URL, init=None, **options):
        self.context = browser.new_context(**{"permissions": ["clipboard-read", "clipboard-write"], **options})
        self.requests = []
        self.errors = []
        self.context.add_init_script(KEEP_TOASTS)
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
        self.page.wait_for_timeout(100)

    def tabs(self, count):
        """The tabs the page opened, once there are that many. A tab can take a moment to show up."""
        for _ in range(600):
            if len(self.context.pages) > count:
                break
            self.page.wait_for_timeout(50)
        self.settle()
        opened = self.context.pages[1:]
        assert len(opened) == count
        for tab in opened:
            tab.wait_for_load_state()
        return opened

    def urls(self):
        return {l["name"]: l["url"] for l in self.page.evaluate("state.generatedLinks")}

    def export(self, kind):
        with self.page.expect_download() as download:
            self.page.evaluate("kind => exportAs(kind)", kind)
        return pathlib.Path(download.value.path()).read_bytes().decode("utf-8")

    def toasts(self):
        return self.page.evaluate("toastsShown")


@pytest.fixture(scope="module")
def shared_page(browser):
    a = App(browser)
    yield a.page
    a.context.close()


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


@pytest.mark.parametrize(
    "source, address",
    [
        ("LeetCode", "https://leetcode.com/u/dana_w/"),
        ("HackerRank", "https://www.hackerrank.com/profile/dana_w"),
        ("Giphy", "https://giphy.com/channel/dana_w"),
        ("Weibo", "https://weibo.com/n/dana_w"),
        ("Tumblr", "https://www.tumblr.com/dana_w"),
        ("Substack", "https://substack.com/@dana_w"),
        ("Gumroad", "https://gumroad.com/dana_w"),
        ("Trakt.tv", "https://app.trakt.tv/users/dana_w"),
    ],
)
def test_profile_links_use_the_address_that_opens_a_profile(app, source, address):
    assert app().search(qUsername="dana_w").urls()[source] == address


def test_sources_that_need_an_id_are_not_offered_a_username(app):
    names = app().search(qUsername="dana_w").urls()
    assert not {"Yelp", "Discord (Lookup)", "Epic Games"} & set(names)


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
              "company", "domain", "ip", "imageUrl", "vin", "licensePlate", "cryptoAddress", "words"}
    assert [t["name"] for t in tools if t["badge"] not in ("free", "freemium", "paid", "cli")] == []
    assert [t["name"] for t in tools if not set(t["fields"]) <= fields] == []
    assert [t["name"] for t in tools if not t["url"].startswith(("https://", "http://"))] == []
    assert len({(t["id"], t["name"]) for t in tools}) == len(tools)


def test_the_page_says_how_old_it_is_and_where_the_current_copy_lives(app):
    a = app()
    footer = a.page.locator(".landing-footer")
    assert re.search(r"Sources checked \d{4}-\d\d-\d\d\b", footer.inner_text())
    assert footer.get_by_role("link", name="Open the latest copy").get_attribute("href") == "https://sysadmindoc.github.io/SPECTRE/"
    a.page.evaluate("showAboutModal()")
    assert "Sources checked" in a.page.locator(".modal").inner_text()


def test_the_live_page_shows_its_version_and_no_link_to_itself(browser):
    # A stand-in for the live site, on a build that has a version number.
    page_html = re.sub(r"const VERSION = '[^']*'", "const VERSION = '9.8.7'", INDEX.read_text(encoding="utf-8"))
    context = browser.new_context()
    try:
        context.route("**/*", lambda route: route.fulfill(body=page_html, content_type="text/html"))
        page = context.new_page()
        page.goto("https://spectre.example/")
        assert "v9.8.7 · Sources checked" in page.locator(".landing-footer").inner_text()
        page.evaluate("showAboutModal()")
        assert "v9.8.7 · Sources checked" in page.locator(".modal").inner_text()
        assert page.get_by_text("Open the latest copy").count() == 0
    finally:
        context.close()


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
    ready = page.evaluate("state.generatedLinks.length")
    page.get_by_role("button", name="Open All").click()
    page.wait_for_timeout(500)
    assert len(seen) == 1 + ready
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


@pytest.mark.parametrize("text, field", [("j.smith@example.com", "qEmail"), ("John Smith", "qFirst"), ("3055550142", "qPhone")])
def test_typing_in_the_main_box_leaves_fields_filled_by_hand_alone(app, text, field):
    a = app()
    a.page.locator("#qUsername").fill("johndoe123")
    a.fill(qDomain="example.com")
    a.page.locator("#mainSearchInput").press_sequentially(text)
    assert a.page.input_value("#" + field) != ""
    assert a.page.input_value("#qUsername") == "johndoe123"
    assert a.page.input_value("#qDomain") == "example.com"


def test_the_main_box_forgets_what_it_filled_in_after_clear(app):
    a = app()
    start_from_main_box(a, "John Smith", "Enter")
    a.page.evaluate("clearAll(); goHome()")
    a.page.locator("#qFirst").fill("Ana")
    a.page.locator("#mainSearchInput").fill("ana@example.com")
    assert a.page.input_value("#qFirst") == "Ana"


@pytest.mark.parametrize(
    "text, fields",
    [
        ("555-123-4567", {"phone": "555-123-4567"}),
        ("(305) 555-0142", {"phone": "(305) 555-0142"}),
        ("+1 305 555 0142", {"phone": "+1 305 555 0142"}),
        ("3055550142", {"phone": "3055550142"}),
        ("+442079460958", {"phone": "+442079460958"}),
        ("612 345 678", {"phone": "612 345 678"}),
        ("22 33 44 55", {"phone": "22 33 44 55"}),
        ("030/12345678", {"phone": "030/12345678"}),
        ("305-555-0142 x12", {"phone": "305-555-0142 x12"}),
        ("8.8.8.8", {"ip": "8.8.8.8"}),
        ("8.8.8[.]8", {"ip": "8.8.8.8"}),
        ("2001:db8::8a2e:370:7334", {"ip": "2001:db8::8a2e:370:7334"}),
        ("::1", {"ip": "::1"}),
        ("http://192.0.2.7:8080/admin", {"ip": "192.0.2.7"}),
        ("1HGBH41JXMN109186", {"vin": "1HGBH41JXMN109186"}),
        ("1hgbh41jxmn109186", {"vin": "1hgbh41jxmn109186"}),
        ("WVWZZZ1JZXW000001", {"vin": "WVWZZZ1JZXW000001"}),
        ("samanthaparks1987", {"username": "samanthaparks1987"}),
        ("1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2", {"cryptoAddress": "1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2"}),
        ("bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq", {"cryptoAddress": "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq"}),
        ("0x" + "aB" * 20, {"cryptoAddress": "0x" + "aB" * 20}),
        ("https://example.com/path?q=1", {"domain": "example.com"}),
        ("hxxps://www.example[.]com/login", {"domain": "example.com"}),
        ("example[.]com", {"domain": "example.com"}),
        ("example.co.uk", {"domain": "example.co.uk"}),
        ("www.index.hu", {"domain": "index.hu"}),
        ("emag.ro", {"domain": "emag.ro"}),
        ("bit.ly/abc", {"domain": "bit.ly"}),
        ("https://example.com/me.jpg", {"imageUrl": "https://example.com/me.jpg"}),
        ("dana@example.com", {"email": "dana@example.com"}),
        ("dana[at]example[dot]com", {"email": "dana@example.com"}),
        ("john.doe", {"username": "john.doe"}),
        ("john-doe", {"username": "john-doe"}),
        ("@dana_w", {"username": "@dana_w"}),
        ("kekt#1835", {"username": "kekt#1835"}),
        ("76561197960287930", {"username": "76561197960287930"}),
        ("christopherwarren", {"username": "christopherwarren"}),
        ("John Smith", {"firstName": "John", "lastName": "Smith"}),
        ("Smith, John", {"firstName": "John", "lastName": "Smith"}),
        ("Maria de la Cruz", {"firstName": "Maria", "lastName": "de la Cruz"}),
        ("José", {"firstName": "José", "lastName": ""}),
        ("Acme Tools LLC", {"company": "Acme Tools LLC"}),
        ("123 Main St", {"streetAddress": "123 Main St"}),
        ("350 5th Ave", {"streetAddress": "350 5th Ave"}),
        ("221B Baker Street", {"streetAddress": "221B Baker Street"}),
        ("3M Company", {"company": "3M Company"}),
        ("84 Lumber Company", {"company": "84 Lumber Company"}),
        ("https://www.tiktok.com/@dana.whitfield", {"domain": "tiktok.com"}),
        ("https://cdn.example.com/a@2x.png", {"imageUrl": "https://cdn.example.com/a@2x.png"}),
        ("mailto:dana@example.com?subject=Hi", {"email": "dana@example.com"}),
        ("192.168.10.0/24", {"ip": "192.168.10.0"}),
        ("dept/sales@example.com", {"email": "dept/sales@example.com"}),
        ("tiktok.com/@dana.whitfield", {"domain": "tiktok.com"}),
        ("tiktok.com:443/@dana.whitfield", {"domain": "tiktok.com"}),
        (chr(0x202A) + "8.8.8.8" + chr(0x202C), {"ip": "8.8.8.8"}),
        (chr(0x200E) + "dana@example.com", {"email": "dana@example.com"}),
    ],
)
def test_the_main_box_recognizes(shared_page, text, fields):
    page = shared_page
    page.locator("#mainSearchInput").fill("")
    page.locator("#mainSearchInput").fill(text)
    typed = page.evaluate("readFields()")
    assert {k: v for k, v in typed.items() if v and k != "country"} == {k: v for k, v in fields.items() if v}
    assert page.locator("#detected").is_visible()


def test_the_recognized_type_can_be_changed(app):
    a = app()
    a.page.locator("#mainSearchInput").fill("john.com")
    assert a.page.input_value("#detectedType") == "domain"
    a.page.get_by_label("Reading this as").select_option(label="Username")
    assert (a.page.input_value("#qUsername"), a.page.input_value("#qDomain")) == ("john.com", "")
    a.page.locator("#mainSearchInput").press("Enter")
    assert a.urls()["GitHub"].endswith("/john.com")


def test_the_type_you_pick_stays_while_you_keep_typing(app):
    a = app()
    box = a.page.locator("#mainSearchInput")
    box.press_sequentially("5551234567")
    assert a.page.input_value("#detectedType") == "phone"
    a.page.get_by_label("Reading this as").select_option(label="Username")
    box.press_sequentially("89")
    assert (a.page.input_value("#qUsername"), a.page.input_value("#qPhone")) == ("555123456789", "")
    # A new search is recognized from scratch.
    box.press("Control+a")
    box.press_sequentially("dana@example.com")
    assert a.page.input_value("#qEmail") == "dana@example.com"
    assert a.page.input_value("#qUsername") == ""


def test_a_field_corrected_on_the_results_page_survives_new_text_in_the_main_box(app):
    a = app()
    start_from_main_box(a, "dana_w", "Enter")
    a.page.locator("#username").fill("whitfield99")
    a.page.locator("#username").press("Enter")
    a.page.get_by_role("button", name="back to the start page").click()
    a.page.locator("#mainSearchInput").fill("John Smith")
    assert a.page.input_value("#qUsername") == "whitfield99"
    assert a.page.input_value("#qFirst") == "John"


def test_a_one_word_name_keeps_the_last_name_filled_in_by_hand(app):
    a = app()
    a.page.locator("#qLast").fill("Whitfield")
    a.page.locator("#mainSearchInput").fill("José")
    a.page.locator("#mainSearchInput").press("Enter")
    assert a.urls()["FastPeopleSearch"].endswith("/name/jos%C3%A9-whitfield")


def test_one_name_alone_says_what_is_missing(app):
    a = app()
    start_from_main_box(a, "José", "Enter")
    assert "need a first and a last name" in a.page.locator("#emptyState").inner_text()


def test_a_phone_extension_stays_out_of_the_number(app):
    assert app().search(qPhone="305-555-0142 ext. 12").urls() == app().search(qPhone="305-555-0142").urls()


def test_a_defanged_image_link_works(app):
    a = app().search(qImageUrl="hxxps://example[.]com/a.jpg")
    assert a.urls()["TinEye"].endswith("https%3A%2F%2Fexample.com%2Fa.jpg")


@pytest.mark.parametrize("typed", ["https://www.Example.com/path?q=1", "example[.]com", "EXAMPLE.COM/", "example.com:8443"])
def test_the_domain_field_takes_a_pasted_link(app, typed):
    assert app().search(qDomain=typed).urls()["crt.sh"] == "https://crt.sh/?q=example.com"


@pytest.mark.parametrize("how", ["Enter", "Search OSINT", "I'm Feeling Lucky"])
def test_an_empty_search_stays_put_and_says_why(app, how):
    a = app()
    a.page.locator("#qCountry").evaluate("c => c.value = 'GB'")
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
    assert v["country"] == ""
    assert "USPhonebook" not in a.urls()
    assert "USPhonebook Phone" in a.urls()


def test_a_link_with_no_known_field_changes_nothing(app):
    a = app(url=URL + "#first=Dana&last=Whitfield")
    a.settle()
    before = a.urls()
    a.page.evaluate("location.hash = '#colour=red&phone='")
    a.settle()
    assert a.urls() == before


LINKED_FIELDS = {
    "qFirst": "Dana", "qLast": "de la Cruz & Söhne", "qUsername": "@dana_w", "qEmail": "dana+x@example.com", "qPhone": "+1 305 555 0142",
    "qCity": "São Paulo", "qState": "FL", "qDomain": "example.com", "qIP": "2001:db8::1", "qCompany": "A=B #1 100%", "qStreet": "1 Main St",
    "qZip": "33952", "qCountry": "CA", "qImageUrl": "https://example.com/a.jpg?x=1&y=" + "z" * 400, "qVIN": "1HGBH41JXMN109186",
    "qPlate": "ABC 123", "qCrypto": "0x" + "ab" * 20,
}


def test_a_copied_link_recreates_the_search(app):
    a = app().search(**LINKED_FIELDS)
    a.page.get_by_role("button", name="Copy link to this search").click()
    assert any("only works on this computer" in t for t in a.toasts())
    link = a.page.evaluate("navigator.clipboard.readText()")
    b = app(url=link)
    assert b.page.evaluate("state.typed") == a.page.evaluate("state.typed")
    assert b.urls() == a.urls()
    assert a.page.url == URL
    assert a.page.evaluate("history.length") == app().page.evaluate("history.length")


def test_there_is_no_link_to_copy_before_a_search(app):
    a = app()
    a.page.evaluate("showResults(); navigator.clipboard.writeText('untouched')")
    a.page.get_by_role("button", name="Copy link to this search").click()
    assert any("Search for something first" in t for t in a.toasts())
    assert a.page.evaluate("navigator.clipboard.readText()") == "untouched"


@pytest.mark.parametrize(
    "link, fields",
    [
        ("#q=dana%40example.com", {"email": "dana@example.com"}),
        ("#q=John%20Smith", {"firstName": "John", "lastName": "Smith"}),
        ("#q=John+Smith&state=FL", {"firstName": "John", "lastName": "Smith", "state": "FL"}),
        ("#q=8.8.8.8", {"ip": "8.8.8.8"}),
        ("#ip=8.8.8.8", {"ip": "8.8.8.8"}),
        ("#image=https%3A%2F%2Fexample.com%2Fa.jpg", {"imageUrl": "https://example.com/a.jpg"}),
        ("#plate=ABC123&vin=1HGBH41JXMN109186", {"licensePlate": "ABC123", "vin": "1HGBH41JXMN109186"}),
    ],
)
def test_links_take_any_field_or_just_q(app, link, fields):
    a = app(url=URL + link)
    a.settle()
    assert {k: v for k, v in a.page.evaluate("state.typed").items() if v and k != "country"} == fields
    assert a.urls()


# What the results page shows


def visible(a):
    return a.page.locator("#resultsGrid .tool-item:visible .tool-name").all_inner_texts()


def test_filters_work_together_and_survive_a_new_search(app):
    a = app().search(qFirst="John", qLast="Smith", qUsername="dana_w", qEmail="dana@example.com")
    everything = len(a.urls())
    a.page.locator("#scopeSelect").select_option("social")
    a.page.get_by_role("button", name="Any price").click()
    assert {r["catId"] for r in a.page.evaluate("state.rows")} == {"social"}
    a.page.locator("#toolSearch").fill("tele")
    assert visible(a) == ["Telegram"]
    assert list(a.urls()) == ["Telegram"]
    assert a.page.locator("#activeCount").inner_text() == "1"
    assert a.page.locator(".category-card").count() == 1
    a.page.locator("#username").fill("someone_else")
    a.page.locator("#username").press("Enter")
    assert visible(a) == ["Telegram"] and a.urls()["Telegram"].endswith("someone_else")
    a.page.locator("#toolSearch").fill("")
    a.page.get_by_role("button", name="All categories").click()
    a.page.get_by_role("button", name="Free", exact=True).click()
    assert len(a.urls()) == everything


def test_each_filter_shows_its_own_state(app):
    a = app().search(qUsername="dana_w")
    pressed = lambda: a.page.locator(".filter-pill[aria-pressed=true]").all_inner_texts()
    assert pressed() == ["Free"]
    assert not a.page.get_by_role("button", name="All categories").is_visible()
    a.page.locator("#scopeSelect").select_option("group:social")
    assert pressed() == ["Free"]
    assert a.page.get_by_role("button", name="All categories").is_visible()
    a.page.get_by_role("button", name="Any price").click()
    assert pressed() == ["Any price"]
    assert a.page.input_value("#scopeSelect") == "group:social"


def test_a_preset_can_be_undone_on_the_results_page(app):
    a = app().search(qUsername="dana_w", qEmail="dana@example.com")
    before = a.urls()
    a.page.evaluate("applyPreset('social')")
    assert a.page.input_value("#scopeSelect") == "group:social"
    assert "Have I Been Pwned" not in a.urls()
    a.page.get_by_role("button", name="All categories").click()
    assert a.urls() == before


def test_open_all_and_copy_touch_only_what_is_on_screen(app):
    a = app().search(qUsername="dana_w")
    a.page.locator("#toolSearch").fill("reddit")
    shown = list(a.urls().values())
    assert 0 < len(shown) < 10
    a.page.evaluate("copyAllLinks()")
    a.settle()
    assert len(a.page.evaluate("navigator.clipboard.readText()").splitlines()) == len(shown)
    a.page.get_by_role("button", name="Open All").click()
    a.tabs(len(shown))


def test_manual_sources_sit_below_ready_ones_and_say_so(app):
    a = app().search(qEmail="dana@example.com")
    card = a.page.locator("[data-category=email]")
    kinds = ["Type it there" in t for t in card.locator(".tool-item").all_text_contents()]
    assert kinds == sorted(kinds) and True in kinds and False in kinds
    assert int(a.page.locator("#activeCount").inner_text()) == len(a.urls())
    assert all("dana%40example.com" in u for u in a.urls().values())


@pytest.mark.parametrize(
    "fields, source, copied",
    [
        ({"qEmail": "Dana@example.com"}, "Emailable", "Dana@example.com"),
        ({"qUsername": "@dana_w"}, "Namechk", "dana_w"),
        ({"qDomain": "hxxps://www.example[.]com/login"}, "DNSdumpster", "example.com"),
        ({"qFirst": "Dana", "qLast": "de la Cruz"}, "Facebook Search", None),
        ({"qStreet": "123 Main St", "qCity": "Denver", "qState": "CO"}, "BlockShopper", "123 Main St, Denver, CO"),
    ],
)
def test_opening_a_manual_source_copies_what_to_type(app, fields, source, copied):
    a = app().search(**fields)
    a.page.evaluate("navigator.clipboard.writeText('untouched')")
    a.page.locator(".tool-name", has_text=source).first.click()
    a.tabs(1)
    a.page.bring_to_front()
    assert a.page.evaluate("navigator.clipboard.readText()") == (copied or "untouched")


def test_a_match_among_the_reference_links_is_shown(app):
    a = app().search(qUsername="dana_w")
    a.page.locator("#toolSearch").fill("bellingcat")
    assert a.page.locator("#activeCount").inner_text() == "0"
    assert not a.page.locator("#emptyState").is_visible()
    assert a.page.locator("[data-category=reference] .tool-item").first.is_visible()


def test_a_preset_filters_the_old_search_when_the_fields_are_empty(app):
    a = app().search(qUsername="dana_w")
    a.fill(username="")
    a.page.evaluate("applyPreset('business')")
    assert a.urls() == {}
    assert "Business" in a.page.locator("#emptyState").inner_text()
    assert any("at least one" in t for t in a.toasts())


def test_buttons_that_disappear_leave_the_keyboard_near_the_results(app):
    a = app().search(qUsername="dana_w")
    focused = "document.activeElement.id"
    a.page.locator("#scopeSelect").select_option("business")
    a.page.get_by_role("button", name="Clear filters").click()
    assert a.page.evaluate(focused) == "resultsHeading"
    a.page.locator("#scopeSelect").select_option("social")
    a.page.get_by_role("button", name="All categories").click()
    assert a.page.evaluate(focused) == "scopeSelect"
    a.page.evaluate("setWaiting(state.generatedLinks.slice(0, 2))")
    a.page.get_by_role("button", name="Dismiss").click()
    assert a.page.evaluate(focused) == "resultsHeading"


def test_a_huge_paste_keeps_its_message_on_screen(app):
    a = app()
    a.page.evaluate("toast('Copied ' + 'x'.repeat(20000), 'success')")
    a.settle()
    a.page.wait_for_timeout(250)
    box = a.page.locator(".toast").bounding_box()
    assert box["x"] >= 0 and box["y"] >= 0


SCROLLING_BOXES = """() => { const boxes = new Set();
    document.querySelectorAll('.tool-item').forEach(e => { while ((e = e.parentElement) !== document.body)
        if (/auto|scroll|hidden/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 1) boxes.add(e.className); });
    return [...boxes]; }"""


@pytest.mark.parametrize("width, height", [(1280, 900), (390, 844)])
def test_only_the_page_scrolls_and_long_cards_start_short(app, width, height):
    a = app(viewport={"width": width, "height": height}).search(qUsername="dana_w")
    card = a.page.locator("[data-category=social]")
    count = a.page.evaluate("state.rows.filter(r => r.catId === 'social').length")
    assert count > 15 and card.locator(".tool-item:visible").count() == 15
    assert a.page.evaluate(SCROLLING_BOXES) == [] and fits(a.page)
    more = card.locator(".show-all")
    assert (more.inner_text(), more.get_attribute("aria-expanded")) == (f"Show all {count}", "false")
    more.click()
    assert (more.get_attribute("aria-expanded"), card.locator(".tool-item:visible").count()) == ("true", count)
    # The keyboard goes on from the first new row, and it isn't underneath the fields.
    assert a.page.evaluate("document.activeElement === document.querySelectorAll('[data-category=social] .tool-name')[15]")
    assert a.page.evaluate("""() => { const e = document.activeElement, box = e.getBoundingClientRect();
        return document.elementFromPoint(box.x + 5, box.y + 5) === e; }""")
    assert a.page.evaluate(SCROLLING_BOXES) == [] and fits(a.page)
    a.page.evaluate("setPrice('all')")
    assert more.get_attribute("aria-expanded") == "true"
    more.click()
    assert card.locator(".tool-item:visible").count() == 15 and more.is_visible()


def test_rows_behind_show_all_still_count(app):
    a = app().search(qUsername="dana_w")
    last = a.page.locator("[data-category=social] .tool-item").last
    name = last.locator(".tool-name").inner_text()
    assert not last.is_visible() and name in a.urls()
    a.page.locator("#toolSearch").fill(name)
    assert last.is_visible() and not a.page.locator("[data-category=social] .show-all").count()


def test_the_fields_and_filters_stay_on_screen(app):
    a = app(viewport={"width": 1280, "height": 900}).search(qUsername="dana_w")
    a.page.evaluate("scrollTo(0, 200)")
    assert a.page.evaluate("[scrollY, document.getElementById('resultsTop').getBoundingClientRect().top]") == [200, 0]
    a.page.locator("#toolSearch").click()
    a.page.locator("#exportDropdown > button").click()
    a.page.locator("#exportMenu").get_by_role("button", name="CSV").click(trial=True)


def test_reference_links_stay_folded_until_asked_for(app):
    a = app().search(qFirst="John", qLast="Smith")
    card = a.page.locator("[data-category=reference]")
    assert not card.locator(".tool-item").first.is_visible()
    card.get_by_role("button").first.click()
    assert card.locator(".tool-item").first.is_visible()
    # Folding survives a redraw.
    a.page.locator("[data-category=people] .category-header").click()
    a.page.get_by_role("button", name="Any price").click()
    assert not a.page.locator("[data-category=people] .tool-item").first.is_visible()
    assert card.locator(".tool-item").first.is_visible()


def test_no_matches_says_what_was_searched_and_offers_to_clear_filters(app):
    a = app().search(qFirst="John", qLast="Smith")
    a.page.evaluate("applyPreset('technical')")
    box = a.page.locator("#emptyState")
    assert box.is_visible()
    for part in ("First name (John)", "Last name (Smith)", "free sources only", "Technical group"):
        assert part in box.inner_text()
    a.page.get_by_role("button", name="Clear filters").click()
    assert not box.is_visible()
    assert len(a.urls()) > 50


def test_a_search_nothing_can_use_does_not_blame_the_filters(app):
    a = app().search(qZip="33952")
    assert "ZIP (33952)" in a.page.locator("#emptyState").inner_text()
    assert "filters" not in a.page.locator("#emptyState").inner_text()
    assert not a.page.get_by_role("button", name="Clear filters").is_visible()


def test_a_search_link_is_not_limited_by_the_last_category(app):
    a = app().search(qUsername="dana_w")
    a.page.locator("#scopeSelect").select_option("social")
    a.page.evaluate("location.hash = '#phone=3055550142'")
    a.settle()
    assert "USPhonebook Phone" in a.urls()


# Keyboard and screen readers

NAMELESS = """root => [...document.querySelectorAll(root + ' button, ' + root + ' input, ' + root + ' select, ' + root + ' a')]
    .filter(e => !e.closest('[hidden]') && !(e.getAttribute('aria-label') || e.labels?.length || e.textContent.replace(/[^\\p{L}\\p{N}]/gu, '')))
    .map(e => e.outerHTML.slice(0, 90))"""
MOUSE_ONLY = """() => [...document.querySelectorAll('[onclick]')].filter(e => !['BUTTON', 'A', 'DIALOG'].includes(e.tagName)
    || (e.tagName === 'A' && !e.hasAttribute('href'))).map(e => e.outerHTML.slice(0, 90))"""


def test_every_control_has_a_name_and_a_keyboard_way_in(app):
    a = app().search(qFirst="John", qLast="Smith", qEmail="dana@example.com")
    a.page.evaluate("showSettingsModal()")
    assert a.page.evaluate(NAMELESS, "body") == []
    assert a.page.evaluate(MOUSE_ONLY) == []


def tab_to(page, name, limit=60):
    """Press Tab until the control with this text or label has the focus, and return everything passed on the way."""
    passed = []
    for _ in range(limit):
        page.keyboard.press("Tab")
        label = page.evaluate("(e => e.getAttribute('aria-label') || e.labels?.[0]?.textContent || e.textContent.trim())(document.activeElement)")
        passed.append(label)
        if name in label:
            ring = page.evaluate("getComputedStyle(document.activeElement).outlineStyle")
            assert ring != "none", name
            return passed
    raise AssertionError(f"{name!r} not reached, passed {passed}")


def test_the_start_page_works_without_a_mouse(app):
    a = app()
    page = a.page
    page.keyboard.type("dana_w")
    passed = tab_to(page, "Advanced Options")
    assert "Phone" not in passed
    assert page.evaluate("document.activeElement.getAttribute('aria-expanded')") == "false"
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.getAttribute('aria-expanded')") == "true"
    tab_to(page, "Phone")
    tab_to(page, "Social")
    page.keyboard.press("Space")
    assert page.evaluate("document.activeElement.getAttribute('aria-pressed')") == "true"
    page.locator("#mainSearchInput").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == "resultsHeading"
    assert "GitHub" in a.urls()


def test_the_results_page_works_without_a_mouse(app):
    a = app().search(qUsername="dana_w")
    page = a.page
    page.locator(".results-logo").focus()
    tab_to(page, "Presets")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.getAttribute('aria-expanded')") == "true"
    tab_to(page, "Social Sweep")
    page.keyboard.press("Escape")
    assert "Presets" in page.evaluate("document.activeElement.textContent")
    assert not page.locator("#presetsMenu").is_visible()
    tab_to(page, "Export")
    page.keyboard.press("Enter")
    tab_to(page, "JSON")
    with page.expect_download():
        page.keyboard.press("Enter")
    tab_to(page, "Social Media")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.getAttribute('aria-expanded')") == "false"
    assert not page.locator("[data-category=social] .tool-item").first.is_visible()


def test_a_dialog_keeps_the_focus_and_gives_it_back(app):
    a = app()
    a.page.get_by_role("button", name="Settings").click()
    dialog = a.page.get_by_role("dialog", name="Settings")
    assert dialog.is_visible()
    for _ in range(6):
        a.page.keyboard.press("Tab")
        assert a.page.evaluate("document.activeElement === document.body || !!document.activeElement.closest('dialog')")
    a.page.keyboard.press("Escape")
    assert not dialog.is_visible()
    assert a.page.evaluate("document.activeElement.textContent") == "Settings"


def test_messages_are_announced(app):
    a = app()
    a.page.evaluate("runSearch()")
    assert "Enter at least one parameter" in a.page.locator("[role=status]", has_text="Enter at least").inner_text()


# Through a reload


WORK_ON_SCREEN = """() => ({
    page: state.mode, shown: [...document.querySelectorAll('.landing-page, .results-page')].filter(e => e.offsetParent).map(e => e.id),
    fields: Object.fromEntries(workFields().map(id => [id, document.getElementById(id).value])),
    filters: [state.price, state.scope, state.text, [...state.collapsed].sort(), [...state.full]],
    pressed: [...document.querySelectorAll('[aria-pressed=true]')].map(b => b.textContent.trim()),
    rows: [...document.querySelectorAll('#resultsGrid .tool-item')].map(e => e.innerText),
    notes: [...document.querySelectorAll('.mark-note')].map(e => e.value),
    marks: document.getElementById('marksSummary').textContent,
    lines: list.map(l => [l.text, l.chosen, l.edits, l.typed, String(l.searched), [...l.marks].map(([id, m]) => [id, String(m.opened), m.verdict, m.note])]), at, base,
    searched: String(state.searched), detected: document.getElementById('detected').hidden, more: document.getElementById('extendedBar').hidden })"""


def reload(a):
    """What the page held just before a reload, and what it holds after."""
    held = a.page.evaluate(WORK_ON_SCREEN)
    a.page.reload()
    a.settle()
    return held, a.page.evaluate(WORK_ON_SCREEN)


@pytest.mark.parametrize("engine", ["chromium", "firefox"])
def test_a_reload_or_coming_back_carries_on(playwright, engine):
    b = getattr(playwright, engine).launch(headless=True)
    a = App(b, permissions=[])
    try:
        a.search(qFirst="John", qLast="Smith", qCity="Denver", qState="CO")
        a.page.get_by_role("button", name="Any price").click()
        a.page.locator("[data-category=people] .category-header").click()
        a.page.evaluate("""() => { const [one, two] = state.rows;
            setMark(one, { opened: new Date(), verdict: 'found' }); setMark(two, { note: 'same <b>street</b>' }); }""")
        a.page.locator("#country").select_option("US")
        a.page.locator("#toolSearch").fill("e")
        held, now = reload(a)
        assert now == held
        assert now["page"] == "results" and "Opened 1, found 1" in now["marks"] and now["filters"][2] == "e"
        a.page.goto("https://example.com/")
        a.page.go_back()
        a.settle()
        assert a.page.evaluate(WORK_ON_SCREEN) == held
        assert a.errors == []
    finally:
        b.close()


def test_a_pasted_list_survives_a_reload(app):
    a = app()
    a.fill(qState="FL")
    paste(a, "dana_w", "dana@example.com", "(305) 555-0142")
    a.page.evaluate("runSearch()")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'nothing' })")
    a.page.locator("#resultsPage").get_by_role("button", name="Next").click()
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'Epieos'), { verdict: 'found', note: 'two hits' })")
    held, now = reload(a)
    assert now == held
    assert (now["at"], now["fields"]["email"], now["base"]["state"]) == (1, "dana@example.com", "FL")
    # The line and the page still share one set of marks, so a new one lands in the export.
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'Epieos'), { note: 'three hits' })")
    a.page.locator("#resultsPage").get_by_role("button", name="Previous").click()
    assert row_of(a, "GitHub").locator(".verdict[aria-pressed=true]").inner_text() == "Nothing"
    assert "three hits" in a.export("csv")


def test_the_start_page_comes_back_as_it_was_left(app):
    a = app()
    paste(a, "dana_w", "jo_b")
    a.page.evaluate("runSearch()")
    a.page.evaluate("goHome()")
    a.page.locator("#mainSearchInput").fill("dana_x")
    held, now = reload(a)
    assert now == held
    assert (now["page"], now["fields"]["qUsername"]) == ("landing", "dana_x")
    # Emptying the box still brings the pasted line back.
    a.page.locator("#mainSearchInput").fill("")
    assert a.page.evaluate("list[0].text") == "dana_w"


def test_clear_and_a_new_tab_start_empty(app):
    a = app().search(qUsername="dana_w")
    assert a.page.evaluate("sessionStorage.length") == 1
    other = a.context.new_page()
    other.goto(URL)
    assert other.evaluate("state.typed") is None
    a.page.evaluate("clearAll()")
    assert a.page.evaluate("sessionStorage.length") == 0
    a.page.reload()
    assert a.page.evaluate("[state.mode, state.typed]") == ["landing", None]
    assert a.page.locator("#qUsername").input_value() == ""


def test_a_link_wins_over_the_kept_search_until_it_is_the_kept_search(app):
    a = app().search(qUsername="dana_w")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found' })")
    a.page.goto("https://example.com/")
    a.page.goto(URL + "#phone=3055550142")
    a.settle()
    assert (a.page.locator("#username").input_value(), a.page.locator("#phone").input_value()) == ("", "3055550142")
    assert a.page.evaluate("state.marks.size") == 0
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'USPhonebook Phone'), { verdict: 'nothing' })")
    held, now = reload(a)
    assert now == held and "nothing 1" in now["marks"]
    # The same link opened again is a fresh start.
    a.page.goto("https://example.com/")
    a.page.goto(URL + "#phone=3055550142")
    a.settle()
    assert a.page.evaluate("[state.typed.phone, state.marks.size]") == ["3055550142", 0]


@pytest.mark.parametrize("kept", ['{"format":999,"typed":{"username":"old"}}', '{"format":1}', "not json", "null"])
def test_a_kept_search_it_cannot_read_is_dropped(app, kept):
    a = app()
    # Written after the page's own copy, on the way out.
    a.page.evaluate("kept => { window.addEventListener('pagehide', () => sessionStorage.setItem('spectre-work', kept)); }", kept)
    a.page.reload()
    a.settle()
    assert a.page.evaluate("[state.mode, state.typed, sessionStorage.length]") == ["landing", None, 0]
    assert a.errors == []


def test_marks_say_so_when_they_cannot_be_kept(app):
    block = "Object.defineProperty(window, 'sessionStorage', { get() { throw new DOMException('denied', 'SecurityError'); } });"
    a = app(init=block).search(qUsername="dana_w")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found' })")
    assert "aren't saved" in a.page.locator("#marksSummary").inner_text()
    a.page.reload()
    assert a.page.evaluate("[state.mode, state.typed]") == ["landing", None]
    assert a.errors == []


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
    assert {i.get_attribute("id") for i in a.page.locator("#quickFields input, #advancedPanel input, #advancedPanel select").all()} == set(EVERY_FIELD)
    a.search(**EVERY_FIELD)
    a.page.evaluate("goHome()")
    assert {k: a.page.input_value("#" + k) for k in EVERY_FIELD} == EVERY_FIELD
    assert a.errors == []


def test_an_image_search_survives_a_filter_change(app):
    a = app().search(qImageUrl="https://example.com/a.jpg")
    before = a.urls()
    assert "TinEye" in before
    a.page.evaluate("setPrice('all')")
    assert set(before) <= set(a.urls())


def test_zip_and_plate_reach_sources(app):
    a = app()
    a.page.evaluate("setPrice('all')")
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
        a.tabs(1)
        notice = a.page.locator("#openNotice")
        assert f"Opened 1 of {total}" in notice.inner_text()
        assert "allow pop-ups" in notice.inner_text().lower()
        for opened in (2, 3):
            a.page.get_by_role("button", name="Open next").click()
            a.tabs(opened)
            assert f"Opened {opened} of {total}" in notice.inner_text()
        assert len({p.url for p in a.context.pages}) == 4
    finally:
        a.context.close()


def test_open_all_opens_everything_when_popups_are_allowed(app):
    a = app().search(qPhone="3055550142")
    a.page.get_by_role("button", name="Open All").click()
    tabs = a.tabs(len(a.urls()))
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


# What came of each source


def row_of(a, name):
    """One source's row. A long card keeps all but its first 15 behind a button, so that gets pressed first."""
    a.page.evaluate("document.querySelectorAll('.show-all[aria-expanded=false]').forEach(showAll)")
    return a.page.locator(".tool-item", has=a.page.get_by_role("link", name=name, exact=True))


def test_opening_a_source_marks_it_with_the_time(app):
    a = app(timezone_id="America/New_York", locale="en-US")
    a.page.clock.set_fixed_time(datetime.datetime(2026, 1, 15, 20, 5, tzinfo=datetime.timezone.utc))
    a.search(qUsername="dana_w")
    assert not a.page.locator("#marksSummary").is_visible()
    row_of(a, "GitHub").get_by_role("link", name="GitHub", exact=True).click()
    a.tabs(1)
    # Not waiting for this tab: a headless browser never finishes loading one opened in the background.
    row_of(a, "GitLab").get_by_role("link", name="GitLab", exact=True).click(button="middle")
    for name in ("GitHub", "GitLab"):
        assert row_of(a, name).locator(".mark-time").inner_text().replace("\u202f", " ") == "Opened 3:05 PM"
    assert a.page.locator(".tool-mark").count() == 2
    summary = a.page.locator("#marksSummary").inner_text()
    assert summary.startswith("Opened 2, found 0, nothing 0, blocked 0.")
    assert "last until you start another search or close this tab" in summary


def test_a_profile_page_links_to_its_archived_copies(app):
    a = app()
    add_source(a, "Town Forum", "https://forum.example/people/{username}")
    a.page.evaluate("closeModal()")
    a.search(qUsername="dana w", qFirst="Dana", qLast="Whitfield")
    links = a.page.evaluate("""Object.fromEntries([...document.querySelectorAll('.tool-item')]
        .map(e => [e.querySelector('.tool-name').textContent, e.querySelector('.archive-link')?.getAttribute('href')]))""")
    assert links["GitHub"] == "https://web.archive.org/web/*/https://github.com/dana%20w"
    assert links["Hacker News"] == "https://web.archive.org/web/*/https://news.ycombinator.com/user?id=dana%20w"
    assert links["Town Forum"].endswith("/https://forum.example/people/dana%20w")
    assert {name for name, link in links.items() if link and link != f"https://web.archive.org/web/*/{a.urls()[name]}"} == set()
    without = {name for name, link in links.items() if not link}
    assert {"X Advanced Search", "TikTok Search", "Reddit Search", "YouTube Search", "Stack Overflow", "Facebook Search", "IDCrawl",
            "Instant Username", "Social Searcher", "Google (username)", "Namechk"} <= without
    assert not without & {"Instagram", "Reddit User", "Steam", "Chess.com"}
    row_of(a, "GitHub").get_by_role("link", name="Archived copies of GitHub").click()
    a.tabs(1)
    assert a.requests[-1].url.startswith("https://web.archive.org/web/*/https://github.com/")
    assert a.page.evaluate("state.marks.size") == 0
    a.page.evaluate("openAllLinks()")
    assert not any("web.archive.org/web/*/https://github" in r.url for r in a.requests[1:])


def test_open_all_marks_only_the_sources_that_opened(blocking_browser):
    a = App(blocking_browser)
    try:
        a.search(qPhone="3055550142")
        a.page.get_by_role("button", name="Open All").click()
        a.tabs(1)
        assert a.page.locator(".tool-mark").count() == 1
        a.page.get_by_role("button", name="Open next").click()
        a.tabs(2)
        assert a.page.locator(".tool-mark").count() == 2
    finally:
        a.context.close()


def test_a_source_takes_one_result_and_a_note(app):
    a = app().search(qUsername="dana_w")
    row = row_of(a, "GitHub")
    row.get_by_role("button", name="Add a result or note for GitHub").click()
    found, blocked = (row.get_by_role("button", name=n, exact=True) for n in ("Found", "Blocked"))
    assert a.page.evaluate("document.activeElement.textContent") == "Found"
    found.click()
    assert found.get_attribute("aria-pressed") == "true"
    blocked.click()
    assert (found.get_attribute("aria-pressed"), blocked.get_attribute("aria-pressed")) == ("false", "true")
    row.get_by_label("Note about GitHub").press_sequentially("asks me to sign in")
    assert a.page.evaluate("[...state.marks.values()]") == [{"opened": None, "verdict": "blocked", "note": "asks me to sign in"}]
    blocked.click()
    assert blocked.get_attribute("aria-pressed") == "false"
    assert row.get_by_label("Note about GitHub").input_value() == "asks me to sign in"


def test_marks_outlast_filters_but_not_another_search(app):
    a = app().search(qUsername="dana_w")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found', note: '<b>\"hi\"</b>' })")
    a.page.evaluate("setText('gitlab')")
    assert a.page.locator(".tool-mark").count() == 0
    a.page.evaluate("setText('')")
    assert row_of(a, "GitHub").get_by_label("Note about GitHub").input_value() == '<b>"hi"</b>'
    assert row_of(a, "GitHub").get_by_role("button", name="Found").get_attribute("aria-pressed") == "true"
    a.page.evaluate("runSearch()")
    assert a.page.locator(".tool-mark").count() == 1
    a.search(username="dana_x")
    assert a.page.locator(".tool-mark").count() == 0
    assert not a.page.locator("#marksSummary").is_visible()


def test_clear_drops_the_marks(app):
    a = app().search(qUsername="dana_w")
    a.page.evaluate("setMark(state.rows[0], { verdict: 'found' })")
    a.page.get_by_role("button", name="Clear", exact=True).click()
    a.search(username="dana_w")
    assert a.page.locator(".tool-mark").count() == 0


def test_every_export_carries_the_marks(app):
    a = app(timezone_id="America/New_York")
    a.page.clock.set_fixed_time(datetime.datetime(2026, 1, 15, 20, 5, tzinfo=datetime.timezone.utc))
    a.search(qUsername="dana_w")
    a.page.evaluate("""() => { const row = name => state.rows.find(r => r.name === name);
        setMark(row('GitHub'), { opened: new Date(), verdict: 'found', note: '=HYPERLINK("http://a.example")' });
        setMark(row('GitLab'), { verdict: 'nothing' }); }""")
    when = "2026-01-15T15:05:00-05:00"
    by_name = {r["name"]: r for r in json.loads(a.export("json"))["results"]}
    assert {k: by_name["GitHub"][k] for k in ("opened", "result", "note")} == {
        "opened": when, "result": "Found", "note": '=HYPERLINK("http://a.example")'}
    assert by_name["GitLab"]["result"] == "Nothing" and not {"opened", "note"} & set(by_name["GitLab"])
    assert not {"opened", "result", "note"} & set(by_name["Bandcamp"])
    rows = {r["Name"]: r for r in csv.DictReader(io.StringIO(a.export("csv").removeprefix("\ufeff")))}
    assert (rows["GitHub"]["Opened"], rows["GitHub"]["Result"]) == (when, "Found")
    assert rows["GitHub"]["Note"] == "'=HYPERLINK(\"http://a.example\")"
    assert (rows["GitLab"]["Opened"], rows["GitLab"]["Result"], rows["GitLab"]["Note"]) == ("", "Nothing", "")
    line = next(l for l in a.export("markdown").splitlines() if l.startswith("- [GitHub]"))
    assert f"**Found**, opened {when}, note: =HYPERLINK" in line


def test_an_export_says_when_filters_hide_marked_sources(app):
    a = app().search(qUsername="dana_w")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found' })")
    a.page.evaluate("setText('gitlab')")
    assert "GitHub" not in a.export("csv")
    assert any("without 1 marked source your filters are hiding" in t for t in a.toasts())


# Windows contrast themes and less motion


def test_a_contrast_theme_still_shows_what_is_chosen(app):
    a = app(forced_colors="active")
    paste(a, "dana_w", "jo_b", "sam_k")
    look = "e => { const s = getComputedStyle(e); return [s.backgroundColor, s.borderTopColor, s.color]; }"
    lines = a.page.locator("#landingPage .list-bar option")
    assert lines.nth(0).evaluate(look)[0] != lines.nth(1).evaluate(look)[0]
    unedged = """() => [...document.querySelectorAll('button')].filter(e => e.offsetParent)
        .filter(e => { const s = getComputedStyle(e); return s.borderTopStyle === 'none' || s.borderTopWidth === '0px' || s.borderTopColor === getComputedStyle(document.body).backgroundColor; })
        .map(e => e.className)"""
    assert a.page.evaluate(unedged) == []
    a.page.evaluate("runSearch()")
    a.page.evaluate("setMark(state.rows[0], { verdict: 'found' })")
    assert a.page.evaluate(unedged) == []
    for chosen, other in ((".filter-pill[aria-pressed=true]", ".filter-pill[aria-pressed=false]"), (".verdict[aria-pressed=true]", ".verdict[aria-pressed=false]")):
        on, off = a.page.locator(chosen).first.evaluate(look), a.page.locator(other).first.evaluate(look)
        assert on[0] != off[0] and on[0] != on[2]


def test_less_motion_means_no_animation(app):
    moving = """() => { toast('Hello'); return [...document.querySelectorAll('*')].filter(e => { const s = getComputedStyle(e);
        return s.animationName !== 'none' || s.transitionDuration.split(', ').some(t => t !== '0s'); }).length; }"""
    assert app().page.evaluate(moving) > 0
    assert app(reduced_motion="reduce").page.evaluate(moving) == 0


# On paper


@pytest.mark.parametrize("theme", ["dark", "light", "hacker"])
def test_a_printed_copy_holds_every_result_and_no_buttons(app, theme):
    a = app(timezone_id="America/New_York", locale="en-US")
    a.page.clock.set_fixed_time(datetime.datetime(2026, 1, 15, 20, 5, tzinfo=datetime.timezone.utc))
    a.search(qUsername="dana_w")
    a.page.evaluate("theme => setTheme(theme)", theme)
    a.page.evaluate("""() => { const row = name => state.rows.find(r => r.name === name);
        setMark(row('GitHub'), { opened: new Date(), verdict: 'found' }); setMark(row('GitHub'), { note: 'same <b>photo</b>' });
        setMark(row('WhatsMyName'), { verdict: 'nothing' }); }""")
    a.page.locator("[data-category=username] .category-header").click()  # folded, which only tidies the screen
    assert not a.page.locator("#printHead").is_visible()
    a.page.emulate_media(media="print")
    head = a.page.locator("#printHead").inner_text()
    assert "Username: dana_w" in head and "January 15, 2026" in head and "3:05:00" in head and "sources checked 2026-" in head
    rows = a.page.evaluate("state.rows.filter(r => r.kind !== 'reference').map(r => r.url)")
    shown = a.page.evaluate("""[...document.querySelectorAll('.tool-name')].filter(e => e.offsetParent)
        .map(e => JSON.parse(getComputedStyle(e, '::after').content))""")
    assert shown == rows and len(rows) > 90
    marked = a.page.locator(".tool-print:visible").all_inner_texts()
    assert any(re.fullmatch(r"Found\. Opened January 15, 2026 at 3:05:00\sPM EST\. Note: same <b>photo</b>", t) for t in marked)
    assert "Type in: dana_w. Nothing" in marked
    assert a.page.locator("#resultsPage :is(button:not(.category-header), input, select):visible").count() == 0
    # Dark words on white: nothing lighter than #555, and no dark boxes behind them.
    assert a.page.evaluate("""() => { const tone = c => Math.max(...c.match(/[\\d.]+/g).slice(0, 3)), seen = [...document.querySelectorAll('#resultsPage *')].filter(e => e.offsetParent);
        return seen.filter(e => { const s = getComputedStyle(e), back = s.backgroundColor; return tone(s.color) > 85 || (back !== 'rgba(0, 0, 0, 0)' && tone(back) < 255); }).map(e => e.className); }""") == []
    assert len(re.findall(rb"/Type\s*/Page\b", a.page.pdf())) > 3


# A pasted list


def paste(a, *lines):
    a.page.evaluate("text => navigator.clipboard.writeText(text)", "\n".join(lines))
    a.page.locator("#mainSearchInput").focus()
    a.page.keyboard.press("Control+V")
    a.settle()


def test_a_pasted_list_is_read_line_by_line_and_opens_nothing(app):
    a = app()
    paste(a, "dana_w", "", "  dana@example.com  ", "(305) 555-0142", "Dana\tCruz")
    start = a.page.locator("#landingPage")
    assert start.get_by_label("Line", exact=True).locator("option").all_inner_texts() == [
        "1. dana_w (Username)", "2. dana@example.com (Email)", "3. (305) 555-0142 (Phone)", "4. Dana Cruz (Name)"]
    assert a.page.locator("#mainSearchInput").input_value() == "dana_w"
    start.get_by_role("button", name="Next").click()
    assert a.page.locator("#qEmail").input_value() == "dana@example.com"
    assert a.page.locator("#qUsername").input_value() == ""
    start.get_by_role("button", name="Previous").click()
    a.page.locator("#mainSearchInput").press("Enter")
    results = a.page.locator("#resultsPage")
    assert a.page.locator("#username").input_value() == "dana_w"
    assert results.get_by_role("button", name="Previous").is_disabled()
    for field, value in (("email", "dana@example.com"), ("phone", "(305) 555-0142"), ("lastName", "Cruz")):
        results.get_by_role("button", name="Next").click()
        assert a.page.locator(f"#{field}").input_value() == value
        assert len([v for v in a.page.evaluate("Object.values(state.typed)") if v]) == (2 if field == "lastName" else 1)
    assert results.get_by_role("button", name="Next").is_disabled()
    assert a.page.evaluate("document.activeElement.getAttribute('aria-label')") == "Line"
    results.get_by_label("Line", exact=True).select_option("1")
    assert "Epieos" in a.page.locator("#resultsGrid").inner_text()
    assert len(a.context.pages) == 1 and a.requests == []


def test_one_pasted_line_is_just_typed_in(app):
    a = app()
    paste(a, "dana_w", "")
    assert not a.page.locator("#landingPage .list-bar").is_visible()
    assert a.page.locator("#qUsername").input_value() == "dana_w"


def test_a_long_list_is_cut_at_fifty_and_says_so(app):
    a = app()
    paste(a, *(f"user_{n}" for n in range(73)))
    assert a.page.locator("#landingPage .list-bar option").count() == 50
    assert any("first 50 of 73" in t for t in a.toasts())


def test_fields_filled_in_by_hand_go_with_every_line_but_edits_stay_with_their_own(app):
    a = app()
    a.fill(qState="FL")
    paste(a, "Dana Cruz", "dana_w", "Sam Hill")
    a.page.locator("#mainSearchInput").press("Enter")
    go = a.page.locator("#resultsPage").get_by_label("Line", exact=True).select_option
    go("1")
    a.search(username="dana_w2", city="Miami")
    go("2")
    typed = a.page.evaluate("Object.fromEntries(Object.entries(state.typed).filter(([, v]) => v))")
    assert typed == {"firstName": "Sam", "lastName": "Hill", "state": "FL"}
    go("1")
    typed = a.page.evaluate("Object.fromEntries(Object.entries(state.typed).filter(([, v]) => v))")
    assert typed == {"username": "dana_w2", "city": "Miami", "state": "FL"}


def test_a_list_can_be_read_another_way_joined_or_dropped(app):
    a = app()
    bar = a.page.locator("#landingPage .list-bar")
    paste(a, "ABC1234", "XYZ987")
    a.page.locator("#detectedType").select_option("licensePlate")
    assert "ABC1234 (License plate)" in bar.inner_text() and "XYZ987 (Username)" in bar.inner_text()
    a.page.get_by_role("button", name="Read every line this way").click()
    assert "XYZ987 (License plate)" in bar.inner_text()
    assert a.page.locator("#qPlate").input_value() == "ABC1234"
    paste(a, "123 Main St", "Denver CO")
    bar.get_by_role("button", name="Join into one line").click()
    assert not bar.is_visible()
    assert a.page.locator("#qStreet").input_value() == "123 Main St Denver CO"
    assert a.page.locator("#qPlate").input_value() == ""
    paste(a, "dana_w", "sam_h")
    bar.get_by_role("button", name="Remove list").click()
    assert not bar.is_visible()
    assert a.page.locator("#mainSearchInput").input_value() == "dana_w"


def test_each_line_keeps_its_marks_and_exports_cover_them_all(app):
    a = app()
    paste(a, "dana_w", "sam_h", "=kim")
    a.page.locator("#mainSearchInput").press("Enter")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found', note: 'hers' })")
    results = a.page.locator("#resultsPage")
    results.get_by_role("button", name="Next").click()
    assert a.page.locator(".tool-mark").count() == 0
    data = json.loads(a.export("json"))
    assert [d["search"] for d in data] == [{"username": "dana_w"}, {"username": "sam_h"}, {"username": "=kim"}]
    assert all(d["searched"] and len(d["results"]) > 40 for d in data)
    marked = [(d["search"]["username"], r["name"], r["note"]) for d in data for r in d["results"] if "result" in r]
    assert marked == [("dana_w", "GitHub", "hers")]
    rows = list(csv.DictReader(io.StringIO(a.export("csv").removeprefix("\ufeff"))))
    assert len(rows) == sum(len(d["results"]) for d in data)
    assert {r["Search"] for r in rows} == {"Username: dana_w", "Username: sam_h", "Username: =kim"}
    text = a.export("markdown")
    assert [line for line in text.splitlines() if line.startswith("## ")] == ["## dana\\_w", "## sam\\_h", "## =kim"]
    assert "https://github.com/sam_h" in text
    assert "Exported CSV for all 3 lines" in " ".join(a.toasts())
    results.get_by_role("button", name="Previous").click()
    assert a.page.locator(".mark-note").input_value() == "hers"


def filled(a):
    return a.page.evaluate("Object.fromEntries(Object.entries(state.typed).filter(([, v]) => v))")


def test_a_lines_marks_and_changes_survive_a_trip_to_the_start_page(app):
    a = app()
    paste(a, "dana_w", "sam_h", "kim_r")
    a.page.locator("#mainSearchInput").press("Enter")
    results, start = a.page.locator("#resultsPage"), a.page.locator("#landingPage")
    a.search(city="Miami")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found', note: 'hers' })")
    results.get_by_role("button", name="SPECTRE").click()
    start.get_by_role("button", name="Next").click()
    assert a.page.locator("#qUsername").input_value() == "sam_h" and a.page.locator("#qCity").input_value() == ""
    # Filled in here, so it goes with every line, the one already searched included.
    a.page.locator("#qState").evaluate("(e) => { e.value = 'FL'; e.dispatchEvent(new Event('input', { bubbles: true })); }")
    start.get_by_role("button", name="Search OSINT").click()
    assert filled(a) == {"username": "sam_h", "state": "FL"}
    results.get_by_role("button", name="Previous").click()
    assert filled(a) == {"username": "dana_w", "city": "Miami", "state": "FL"}
    results.get_by_label("Line", exact=True).select_option("2")
    assert filled(a) == {"username": "kim_r", "state": "FL"}
    assert a.errors == []


def test_going_home_and_searching_again_keeps_a_lines_marks(app):
    a = app()
    paste(a, "dana_w", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    a.search(username="dana_w2", city="Miami")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found', note: 'hers' })")
    a.page.locator("#resultsPage").get_by_role("button", name="SPECTRE").click()
    start = a.page.locator("#landingPage")
    start.get_by_role("button", name="Next").click()
    start.get_by_role("button", name="Previous").click()
    assert a.page.locator("#qCity").input_value() == "Miami"
    start.get_by_role("button", name="Search OSINT").click()
    assert filled(a) == {"username": "dana_w2", "city": "Miami"}
    assert a.page.locator(".mark-note").input_value() == "hers"


def test_filters_work_while_a_line_waits_to_be_searched(app):
    a = app()
    paste(a, "dana_w", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    a.page.locator("#resultsPage").get_by_role("button", name="SPECTRE").click()
    a.page.locator("#landingPage").get_by_role("button", name="Next").click()
    a.page.locator(".cat-pill").first.click()
    a.page.evaluate("showSettingsModal(); hideSource('social/GitHub', true)")
    assert a.errors == []


def test_marks_stay_with_the_search_they_were_made_on(app):
    a = app()
    paste(a, "dana_w", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found', note: 'hers' })")
    a.page.locator("#resultsPage").get_by_role("button", name="SPECTRE").click()
    box = a.page.locator("#mainSearchInput")
    box.press("End")
    box.press_sequentially("99")
    data = json.loads(a.export("json"))
    assert data[0]["search"] == {"username": "dana_w99"} and "hers" not in json.dumps(data)
    box.press("Backspace")
    box.press("Backspace")
    # Already a username, so reading every line as one changes nothing.
    a.page.get_by_role("button", name="Read every line this way").click()
    assert "hers" in a.export("json")
    box.press("Enter")
    assert a.page.locator(".mark-note").input_value() == "hers"


@pytest.fixture
def two_lines(app):
    """dana_w and sam_h, with a city added and a mark made on the first line's results, and back on the start page."""
    a = app()
    paste(a, "dana_w", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    a.search(city="Miami")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitHub'), { verdict: 'found', note: 'hers' })")
    a.page.locator("#resultsPage").get_by_role("button", name="SPECTRE").click()
    return a


def test_emptying_the_main_box_leaves_the_line_as_it_was(two_lines):
    a, start = two_lines, two_lines.page.locator("#landingPage")
    box = a.page.locator("#mainSearchInput")
    box.press("Control+A")
    box.press("Delete")
    assert a.page.locator("#qUsername").input_value() == "" and a.page.locator("#qCity").input_value() == ""
    start.get_by_role("button", name="Next").click()
    assert a.page.locator("#qUsername").input_value() == "sam_h"
    start.get_by_role("button", name="Previous").click()
    box.press("Control+A")
    box.press("Delete")
    box.press("Enter")
    assert filled(a) == {"username": "dana_w", "city": "Miami"}
    assert a.page.locator(".mark-note").input_value() == "hers"


def test_deleting_a_line_one_letter_at_a_time_leaves_it_as_it_was(two_lines):
    a, box = two_lines, two_lines.page.locator("#mainSearchInput")
    box.press("End")
    for _ in "dana_w":
        box.press("Backspace")
    assert box.input_value() == ""
    box.press("Enter")
    assert filled(a) == {"username": "dana_w", "city": "Miami"}
    assert a.page.locator(".mark-note").input_value() == "hers"


def test_typing_a_line_back_brings_back_its_changes(two_lines):
    a, box = two_lines, two_lines.page.locator("#mainSearchInput")
    box.press("End")
    box.press_sequentially("9")
    assert a.page.locator("#qCity").input_value() == ""
    box.press("Backspace")
    assert a.page.locator("#qCity").input_value() == "Miami"
    # A city for every line, typed halfway through, beats the one this line had.
    box.press_sequentially("9")
    a.page.locator("#advancedToggle").click()
    a.page.locator("#qCity").press_sequentially("Boston")
    box.press("End")
    box.press("Backspace")
    box.press("Enter")
    assert filled(a) == {"username": "dana_w", "city": "Boston"}


def test_with_the_main_box_emptied_the_fields_on_screen_are_what_counts(app):
    a = app()
    box, start = a.page.locator("#mainSearchInput"), a.page.locator("#landingPage")
    a.page.locator("#advancedToggle").click()

    def begin(*lines):
        paste(a, *lines)
        box.press("Control+A")
        box.press("Delete")

    begin("dana_w", "sam_h")
    a.page.locator("#qUsername").press_sequentially("zed")
    start.get_by_role("button", name="Remove list").click()
    assert a.page.locator("#qUsername").input_value() == "zed"
    a.page.locator("#qUsername").fill("")
    # Typed by hand, so it goes with a second list too.
    begin("dana_w", "sam_h")
    a.page.locator("#qUsername").press_sequentially("zed")
    paste(a, "Kim Lee", "Ana Cruz")
    start.get_by_role("button", name="Next").click()
    assert a.page.locator("#qUsername").input_value() == "zed"
    start.get_by_role("button", name="Remove list").click()
    a.page.locator("#qUsername").fill("")
    begin("Dana Whitfield", "sam_h")
    a.page.locator("#qFirst").press_sequentially("Kim")
    box.press("Enter")
    assert filled(a) == {"firstName": "Kim"}
    assert a.errors == []


def test_a_space_before_the_comma_keeps_the_marks_in_an_export(app):
    a = app()
    paste(a, "Whitfield , Dana", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    a.page.evaluate("setMark(state.rows.find(r => r.kind === 'ready'), { verdict: 'found', note: 'hers' })")
    data = json.loads(a.export("json"))
    assert data[0]["search"] == {"firstName": "Dana", "lastName": "Whitfield"} and "hers" in json.dumps(data)


def test_an_export_says_when_a_changed_line_leaves_marks_out(two_lines):
    a, start = two_lines, two_lines.page.locator("#landingPage")
    start.get_by_role("button", name="Next").click()
    a.page.locator("#advancedToggle").click()
    a.page.locator("#qState").press_sequentially("FL")
    a.page.locator("#qState").press("Enter")
    assert "hers" not in a.export("json")
    assert "without 1 mark from before a line's search changed" in " ".join(a.toasts())


def test_half_a_link_on_a_line_of_its_own_breaks_nothing(app):
    a = app()
    paste(a, "tel:", "mailto:", "sam_h")
    a.page.locator("#landingPage").get_by_role("button", name="Remove list").click()
    a.page.locator("#mainSearchInput").press("End")
    a.page.locator("#mainSearchInput").press_sequentially("3055550142")
    a.page.locator("#mainSearchInput").press("Enter")
    assert filled(a) == {"phone": "tel:3055550142"} and a.errors == []


def test_a_space_after_a_line_changes_nothing(two_lines):
    a, box = two_lines, two_lines.page.locator("#mainSearchInput")
    box.press("End")
    box.press_sequentially(" ")
    assert a.page.locator("#qCity").input_value() == "Miami"
    box.press("Enter")
    assert filled(a) == {"username": "dana_w", "city": "Miami"}
    assert a.page.locator(".mark-note").input_value() == "hers"


def test_removing_the_list_keeps_the_search_on_screen(two_lines):
    a, start = two_lines, two_lines.page.locator("#landingPage")
    start.get_by_role("button", name="Remove list").click()
    start.get_by_role("button", name="Search OSINT").click()
    assert filled(a) == {"username": "dana_w", "city": "Miami"}
    assert a.page.locator(".mark-note").input_value() == "hers"


def test_a_field_changed_on_the_start_page_goes_with_every_line(two_lines):
    a, start = two_lines, two_lines.page.locator("#landingPage")
    a.page.locator("#advancedToggle").click()
    a.page.locator("#qCity").press("Control+A")
    a.page.locator("#qCity").press_sequentially("Boston")
    # The line fills this one in itself, so it's changed for that line alone.
    a.page.locator("#qUsername").press("End")
    a.page.locator("#qUsername").press_sequentially("2")
    start.get_by_role("button", name="Next").click()
    assert (a.page.locator("#qUsername").input_value(), a.page.locator("#qCity").input_value()) == ("sam_h", "Boston")
    start.get_by_role("button", name="Previous").click()
    start.get_by_role("button", name="Search OSINT").click()
    assert filled(a) == {"username": "dana_w2", "city": "Boston"}


def test_a_line_with_nothing_to_search_for_can_come_first(app):
    a = app()
    paste(a, "@", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    assert a.page.locator("#emptyState").is_visible() and a.page.locator(".tool-item").count() == 0
    a.page.locator("#resultsPage").get_by_role("button", name="Next").click()
    assert a.page.locator(".tool-item").count() > 40


def test_a_line_with_nothing_to_search_for_shows_no_results(app):
    a = app()
    paste(a, "dana_w", "@", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    a.page.locator("#resultsPage").get_by_role("button", name="Next").click()
    assert a.page.locator(".tool-item").count() == 0 and a.page.locator("#emptyState").is_visible()
    a.page.locator("#toolSearch").fill("git")
    a.page.locator("#toolSearch").fill("")
    assert [len(d["results"]) > 40 for d in json.loads(a.export("json"))] == [True, False, True]
    a.page.locator("#resultsPage").get_by_role("button", name="Next").click()
    assert a.page.locator(".tool-item").count() > 40
    assert a.errors == []


def test_clear_drops_the_list(app):
    a = app()
    paste(a, "dana_w", "sam_h")
    a.page.locator("#mainSearchInput").press("Enter")
    assert a.page.locator("#resultsPage .list-bar").is_visible()
    a.page.get_by_role("button", name="Clear", exact=True).click()
    assert not a.page.locator("#resultsPage .list-bar").is_visible()
    a.search(username="dana_w")
    assert isinstance(json.loads(a.export("json")), dict)


# People's own sources


def add_source(a, name, url, category="social"):
    a.page.evaluate("document.getElementById('modal').open || showSettingsModal()")
    a.page.locator("#sourceName").fill(name)
    a.page.locator("#sourceUrl").fill(url)
    a.page.locator("#sourceCategory").select_option(category)
    a.page.get_by_role("button", name="Add source").click()
    return a.page.locator("#sourceStatus").inner_text()


def test_an_added_source_joins_every_search_it_fits_and_lasts(app):
    a = app()
    count = a.page.evaluate("sourceCount()")
    # Court records don't come up for a username, but a source someone added there for one does.
    assert add_source(a, "Town Forum", "https://forum.example/u/{username}?tab=posts", "court") == "Added Town Forum."
    assert a.page.evaluate("sourceCount()") == count + 1
    a.page.reload()
    a.search(qUsername="dana w")
    assert a.urls()["Town Forum"] == "https://forum.example/u/dana%20w?tab=posts"
    assert "forum.example" in row_of(a, "Town Forum").inner_text() and "yours" in row_of(a, "Town Forum").inner_text().lower()
    assert "Town Forum" in a.export("csv")
    a.search(username="", email="dana@example.com")
    assert "Town Forum" not in a.urls()
    assert a.errors == []


@pytest.mark.parametrize(
    "name, url, why",
    [
        ("Bad", "javascript:alert('{username}')", "has to start with https://"),
        ("Bad", "  JavaScript:alert(1)//{username}", "has to start with https://"),
        ("Bad", "data:text/html,{username}", "has to start with https://"),
        ("Bad", "http://a.example/{username}", "has to start with https://"),
        ("Bad", "https://a.example/{user}", "doesn't know {user}"),
        ("Bad", "https://a.example/{constructor}", "doesn't know {constructor}"),
        ("Bad", "https://a.example/{username", "doesn't know {username"),
        ("Bad", "https://real.example@a.example/{username}", "doesn't look right"),
        ("Bad", "https://", "doesn't look right"),
        ("", "https://a.example/{username}", "Give the source a name"),
        ("github", "https://a.example/{username}", "already has a source called github"),
    ],
)
def test_a_source_that_would_not_work_is_refused_with_the_reason(app, name, url, why):
    a = app()
    assert why in add_source(a, name, url)
    assert a.page.evaluate("mine.added") == []
    assert a.page.evaluate("localStorage.getItem('spectre-sources')") is None


def test_an_added_name_is_shown_as_text(app):
    a = app()
    name = """<img src=x onerror="window.hit=1">"']"""
    add_source(a, name, "https://a.example/?q={username}&x=<b>\"'")
    assert name in a.page.locator("#ownSources").inner_text()
    a.page.evaluate("closeModal()")
    a.search(qUsername="dana")
    row = row_of(a, name)
    row.get_by_role("link").click()
    a.tabs(1)
    row.get_by_role("button", name="Found").click()
    assert row.get_by_role("button", name="Found").get_attribute("aria-pressed") == "true"
    assert a.page.evaluate("window.hit") is None and a.page.locator("#resultsGrid img").count() == 0


def test_removing_a_source_hands_back_its_details(app):
    a = app()
    add_source(a, "One", "https://one.example/{username}")
    add_source(a, "Two", "https://two.example/{email}", "email")
    a.page.get_by_role("button", name="Remove One").click()
    assert a.page.locator("#sourceUrl").input_value() == "https://one.example/{username}"
    assert a.page.evaluate("mine.added.map(s => s.name)") == ["Two"]
    assert not a.page.evaluate("toolsDB.social.tools.some(t => t.own)")
    a.page.get_by_role("button", name="Add source").click()
    assert a.page.evaluate("mine.added.map(s => s.name)") == ["Two", "One"]


def test_a_hidden_source_stays_out_of_every_search_until_it_is_ticked_again(app):
    a = app()
    count = a.page.evaluate("sourceCount()")
    a.page.evaluate("showSettingsModal()")
    a.page.locator("#findSource").fill("github")
    a.page.get_by_role("checkbox", name="GitHub", exact=True).uncheck()
    assert "Hid GitHub" in a.page.locator("#hideStatus").inner_text()
    a.page.reload()
    a.search(qUsername="dana_w")
    assert "GitHub" not in a.urls() and "GitLab" in a.urls()
    assert a.page.locator("#totalCount").inner_text() == str(count - 1)
    a.page.evaluate("showSettingsModal()")
    assert "Social Media (1 hidden)" in a.page.locator("#builtInSources").inner_text()
    a.page.get_by_role("button", name="Tick them all again").click()
    assert "GitHub" in a.urls()


def test_hiding_a_source_leaves_every_mark_on_its_own_row(app):
    a = app().search(qUsername="dana_w")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'GitLab'), { verdict: 'found' })")
    a.page.evaluate("showSettingsModal(); hideSource('social/GitHub', true); closeModal()")
    marked = a.page.locator(".tool-item[data-verdict]")
    assert marked.count() == 1 and "GitLab" in marked.inner_text()


def test_sources_move_to_another_browser_in_a_file(app, tmp_path):
    a, b = app(), app()
    add_source(a, "Town Forum", "https://forum.example/u/{username}")
    a.page.evaluate("hideSource('social/GitHub', true)")
    with a.page.expect_download() as download:
        a.page.get_by_role("button", name="Export sources").click()
    data = json.loads(pathlib.Path(download.value.path()).read_text(encoding="utf-8"))
    data["added"].append({"name": "Bad", "url": "javascript:alert(1)", "category": "social"})
    data["added"].append("nonsense")
    data["hidden"].append("social/No Such Site")
    file = tmp_path / "sources.json"
    file.write_text(json.dumps(data), encoding="utf-8")
    b.page.evaluate("showSettingsModal()")
    status = b.page.locator("#fileStatus")
    b.page.locator("#sourceFile").set_input_files(file)
    status.filter(has_text="Added").wait_for()
    assert "Added 1 and hid 1. Left out 2. The address for Bad has to start with https://." in status.inner_text()
    b.page.locator("#sourceFile").set_input_files(file)
    status.filter(has_text="Added 0 and hid 0").wait_for()
    b.page.evaluate("closeModal()")
    b.search(qUsername="dana")
    assert "Town Forum" in b.urls() and "GitHub" not in b.urls() and "Bad" not in b.urls()
    file.write_text("[1, 2", encoding="utf-8")
    b.page.evaluate("showSettingsModal()")
    b.page.locator("#sourceFile").set_input_files(file)
    status.filter(has_text="isn't a list of sources").wait_for()
    assert b.errors == [] and b.page.evaluate("mine.added.length") == 1


@pytest.mark.parametrize("saved", ["{", "null", "[]", '{"added": 5, "hidden": {}}', '{"added": [null, {"name": "x"}], "hidden": [7]}',
                                   '{"added": [{"name": {"toString": 1, "valueOf": 1}, "url": "https://a.example", "category": "social"}]}',
                                   '{"added": [{"name": "x", "url": "https://a.example", "category": {"toString": 1, "valueOf": 1}}]}'])
def test_a_damaged_saved_list_never_stops_the_page(app, saved):
    a = app()
    a.page.evaluate("text => localStorage.setItem('spectre-sources', text)", saved)
    a.page.reload()
    assert "GitHub" in a.search(qUsername="dana").urls()
    assert a.errors == [] and a.page.evaluate("mine") == {"added": [], "hidden": []}


def test_sources_work_until_the_page_closes_when_nothing_can_be_saved(app):
    a = app(init="Storage.prototype.setItem = () => { throw new Error('full'); };")
    assert "won't save it" in add_source(a, "Town Forum", "https://forum.example/u/{username}")
    a.page.evaluate("closeModal()")
    assert "Town Forum" in a.search(qUsername="dana").urls()


def test_two_tabs_keep_each_others_sources(app):
    a = app()
    b = App.__new__(App)
    b.context, b.errors, b.page = a.context, a.errors, a.context.new_page()
    b.page.goto(URL)
    b.search(qUsername="dana")
    b.page.evaluate("showSettingsModal()")
    add_source(a, "Town Forum", "https://forum.example/u/{username}")
    wait_until(b.page, "mine.added.length === 1")
    assert "Town Forum" in b.urls() and "Town Forum" in b.page.locator("#modal").inner_text()
    add_source(b, "City Forum", "https://city.example/{username}")
    wait_until(a.page, "mine.added.length === 2")
    a.page.reload()
    assert a.page.evaluate("mine.added.map(s => s.name)") == ["Town Forum", "City Forum"]
    assert a.errors == []


def test_marks_go_when_another_tab_changes_the_source(app):
    a = app()
    add_source(a, "Town Forum", "https://forum.example/u/{username}")
    a.page.evaluate("closeModal()")
    a.search(qUsername="dana")
    a.page.evaluate("['Town Forum', 'GitHub'].forEach(name => setMark(state.rows.find(r => r.name === name), { verdict: 'found', note: 'old' }))")
    b = a.context.new_page()
    b.goto(URL)
    b.evaluate("showSettingsModal(); removeSource(0); addSource({ name: 'Town Forum', url: 'https://new.example/{username}', category: 'social' }); sourcesChanged('')")
    wait_until(a.page, "mine.added[0]?.url.includes('new.example')")
    assert a.page.evaluate("[...state.marks.keys()]") == ["social/GitHub"]


def test_marks_go_with_a_removed_source(app):
    a = app()
    add_source(a, "Town Forum", "https://forum.example/u/{username}")
    a.search(qUsername="dana")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'Town Forum'), { verdict: 'found', note: 'old' })")
    a.page.evaluate("removeSource(0)")
    add_source(a, "Town Forum", "https://another.example/{username}")
    assert a.page.locator(".tool-mark").count() == 0


def test_a_name_with_hidden_characters_can_still_be_marked(app):
    a = app()
    assert a.page.evaluate("addSource({ name: 'Town' + String.fromCharCode(10, 1) + 'Forum', url: 'https://f.example/{username}', category: 'social' })") == ""
    a.search(qUsername="dana")
    a.page.evaluate("setMark(state.rows.find(r => r.name === 'Town Forum'), { verdict: 'found' })")
    assert a.page.locator('.tool-item[data-verdict="found"]').count() == 1


def test_a_space_or_quote_in_an_own_address_keeps_its_markdown_link(app):
    a = app()
    add_source(a, "Town Forum", 'https://forum.example/?q="{username}" <new>')
    text = a.search(qUsername="dana").export("markdown")
    assert "[Town Forum](https://forum.example/?q=%22dana%22%20%3Cnew%3E)" in text


ZERO_X_ONLY = {"Etherscan", "BscScan", "Polygonscan", "Arbiscan", "Optimism Explorer", "DeBank"}


@pytest.mark.parametrize("address, gone", [
    ("1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2", ZERO_X_ONLY),
    ("3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy", ZERO_X_ONLY),
    ("bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq", ZERO_X_ONLY),
    ("0x" + "aB" * 20, {"Wallet Explorer"}),
    ("TJRabPrwbZy45sbavfcjinPJC18kjpRTv8", set()),
    ("vitalik.eth", set()),
])
def test_an_address_only_goes_to_explorers_that_read_it(app, address, gone):
    a = app().search(qCrypto=address)
    every = set(a.page.evaluate("toolsDB.crypto.tools.filter(t => t.badge === 'free').map(t => t.name)"))
    shown = set(a.page.evaluate("state.rows.filter(r => r.catId === 'crypto').map(r => r.name)"))
    assert every - shown == gone and {"Blockchain.com", "Blockchair"} <= shown


def test_it_says_so_when_every_fitting_source_is_hidden(app):
    a = app()
    a.page.evaluate("setPrice('all')")
    a.search(qVIN="1M8GDM9AXKP042788")
    a.page.evaluate("showSettingsModal(); state.rows.map(r => `${r.catId}/${r.source}`).forEach(id => hideSource(id, true)); closeModal()")
    assert "You hid every source that works with that" in a.page.locator("#emptyState").inner_text()


# Building addresses


@pytest.mark.parametrize(
    "fields, source, expected",
    [
        ({"qCompany": "AT&T Corp #1"}, "SEC EDGAR", "company=AT%26T%20Corp%20%231&"),
        ({"qCompany": "AT&T Corp #1"}, "LinkedIn Company", "https://www.linkedin.com/company/AT%26T-Corp-%231/"),
        ({"qCompany": "Johnson & Johnson"}, "SAM.gov", "%5Bvalue%5D=Johnson%2520%2526%2520Johnson"),
        ({"qCompany": "Moulin & Fils"}, "Annuaire des Entreprises (FR)", "?terme=Moulin%20%26%20Fils"),
        ({"qFirst": "Mary Ann", "qLast": "Smith & Co"}, "GovInfo", "/%7B%22query%22%3A%22mary%20ann%20smith%20%26%20co%22%2C%22offset%22%3A0%7D"),
        ({"qFirst": "Ada", "qLast": "Lovelace"}, "Boardreader", "https://boardreader.com/s/ada%20lovelace.html"),
        ({"qFirst": "Ada", "qLast": "Lovelace"}, "Yasni", "https://www.yasni.com/ada+lovelace/check+people"),
        ({"qCompany": "Bank of America"}, "Owler", "https://www.owler.com/company/bankofamerica"),
        ({"qCompany": "AT&T"}, "Owler", "https://www.owler.com/company/att"),
        ({"qFirst": "Maria", "qLast": "de la Cruz"}, "Newspapers.com", "/results/?keyword=%22maria+de%20la%20cruz%22"),
        ({"qEmail": "a+b@example.com"}, "Have I Been Pwned", "https://haveibeenpwned.com/account/a%2Bb%40example.com"),
        ({"qFirst": "Maria", "qLast": "de la Cruz"}, "FastPeopleSearch", "/name/maria-de-la-cruz"),
        ({"qFirst": "Maria", "qLast": "de la Cruz"}, "Google Exact", "%22maria+de%20la%20cruz%22"),
        ({"qFirst": "Pat", "qLast": "O'Brien"}, "FastPeopleSearch", "/name/pat-o'brien"),
        ({"qFirst": "José", "qLast": "Díaz"}, "FastPeopleSearch", "/name/jos%C3%A9-d%C3%ADaz"),
        ({"qFirst": "Ann", "qLast": "$&x"}, "FastPeopleSearch", "/name/ann-%24%26x"),
        ({"qUsername": "dana_w"}, "Cash App", "https://cash.app/$dana_w"),
        ({"qImageUrl": "https://example.com/a b.jpg?x=1&y=2"}, "TinEye",
         "url=https%3A%2F%2Fexample.com%2Fa%20b.jpg%3Fx%3D1%26y%3D2"),
        ({"qIP": "2001:4860:4860::8888"}, "RDAP IP Lookup", "?type=ip&object=2001%3A4860%3A4860%3A%3A8888"),
        ({"qVIN": "1hgcm82633a004352"}, "NHTSA VIN Data", "/DecodeVinValues/1HGCM82633A004352?format=xml"),
        ({"qImageUrl": "https://example.com/a.jpg"}, "ImgOps", "https://imgops.com/start?url=https%3A%2F%2Fexample.com%2Fa.jpg"),
    ],
)
def test_typed_values_reach_the_source_whole(app, fields, source, expected):
    a = app()
    a.page.evaluate("setPrice('all')")
    assert expected in a.search(**fields).urls()[source]


@pytest.mark.parametrize("username", ["@handle", "kekt#1835", "john doe", "100%", "a|b"])
def test_every_address_offered_is_one_the_browser_can_open(app, username):
    a = app()
    a.page.evaluate("setPrice('all')")
    urls = a.search(qUsername=username).urls()
    assert len(urls) > 40
    assert a.page.evaluate("us => us.filter(u => { try { new URL(u); return false; } catch { return true; } })", list(urls.values())) == []
    assert ("Bandcamp" in urls) == (username == "@handle")
    if username == "@handle":
        assert urls["Bandcamp"] == "https://handle.bandcamp.com"


def web_searches(a):
    """What each search engine row looks for: {"Google (email)": '"dana@example.com"', ...}"""
    rows = a.page.evaluate("state.rows.filter(r => r.catId === 'search').map(r => [r.name, r.url])")
    return {name: parse_qs(urlsplit(url).query)["q"][0] for name, url in rows if name.split(" (")[0] in ENGINES}


ENGINES = ("Google", "Bing", "DuckDuckGo", "Brave Search")


@pytest.mark.parametrize("field, typed, what, words", [
    ("qEmail", "Dana@Example.com", "email", '"dana@example.com"'),
    ("qUsername", "@dana_w", "username", '"dana_w"'),
    ("qCompany", 'Smith & "Sons"', "company", '"Smith &  Sons"'),
    ("qStreet", "350 5th Ave", "address", '"350 5th Ave"'),
    ("qVIN", "1m8gdm9axkp042788", "VIN", '"1M8GDM9AXKP042788"'),
    ("qPlate", "abc 1234", "license plate", '"ABC 1234"'),
    ("qCrypto", "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa", "crypto address", '"1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"'),
    ("qPhone", "305.555.0142 x12", "phone number", '"305-555-0142" OR "(305) 555-0142" OR "3055550142" OR "+13055550142"'),
    ("qPhone", "+1 613 555 0142", "phone number", '"613-555-0142" OR "(613) 555-0142" OR "6135550142" OR "+16135550142"'),
    ("qPhone", "0044 20 7946 0000", "phone number", '"+442079460000" OR "442079460000"'),
    ("qPhone", "020 7946 0000", "phone number", '"020 7946 0000" OR "02079460000"'),
])
def test_the_web_can_be_searched_for_anything_typed(app, field, typed, what, words):
    assert web_searches(app().search(**{field: typed})) == {f"{engine} ({what})": words for engine in ENGINES}
    assert field != "qPhone" or len(words.split()) <= 10  # all Bing reads


def test_two_things_typed_get_a_web_search_each(app):
    a = app().search(qFirst="Dana", qLast="Whitfield", qEmail="dana@example.com", qStreet="350 5th Ave", qCity="New York", qState="NY")
    found = web_searches(a)
    assert found["Bing"] == "dana whitfield New York NY"
    assert found["Bing (email)"] == '"dana@example.com"'
    assert found["Bing (address)"] == '"350 5th Ave" New York NY'
    assert len(found) == 12
    assert "q=%22dana+whitfield%22%20New%20York%20NY" in a.urls()["Google Exact"]


def test_a_domain_gets_the_site_search(app):
    a = app().search(qDomain="example.com")
    assert a.urls()["Google Site Search"] == "https://www.google.com/search?q=site:example.com"
    assert web_searches(a) == {}


def test_hiding_an_engine_hides_all_its_searches(app):
    a = app()
    a.page.evaluate("showSettingsModal(); hideSource('search/Google', true)")
    a.page.keyboard.press("Escape")
    a.search(qFirst="Dana", qLast="Whitfield", qEmail="dana@example.com", qPhone="305-555-0142")
    names = set(web_searches(a))
    assert not any(name.startswith("Google") for name in names) and {"Bing", "Bing (email)", "Bing (phone number)"} <= names


def test_archive_today_is_gone_under_every_name(app):
    a = app()
    a.page.evaluate("""localStorage.setItem('spectre-sources', '{"added":[],"hidden":["archive/Archive.today","archive/Perma.cc"]}')""")
    a.page.reload()
    assert a.page.evaluate("mine.hidden") == ["archive/Perma.cc"]
    a.page.get_by_role("button", name="Settings").first.click()
    assert not a.page.locator("[data-id='archive/Perma.cc']").is_checked()
    a.page.keyboard.press("Escape")
    a.search(qDomain="example.com")
    assert a.urls()["Megalodon"] == "https://megalodon.jp/?url=http%3A%2F%2Fexample.com%2F"
    assert not re.search(r"archive\.(today|is|ph|li|vn|fo|md)\b", a.page.evaluate("JSON.stringify(toolsDB)"))


def test_sites_that_drop_the_search_ask_for_it_to_be_typed(app):
    a = app().search(qPhone="305-555-0142", qDomain="example.com", qVIN="1M8GDM9AXKP042788",
                     qImageUrl="https://example.com/a.jpg")
    kinds = a.page.evaluate("Object.fromEntries(state.rows.map(r => [r.name, r.kind]))")
    names = ("ICANN WHOIS", "Phone Validator", "Spy Dialer", "VINDecoder.net", "NHTSA Recalls", "Baidu Images")
    assert {name: kinds[name] for name in names} == dict.fromkeys(names, "manual")


def test_every_placeholder_is_a_field_the_page_fills_in(app):
    a = app()
    unknown = a.page.evaluate(
        """() => { const keys = Object.keys(getInputValues()); return Object.values(toolsDB).flatMap(c => c.tools)
            .filter(t => [...t.url.matchAll(/\\{([^}|]*)[^}]*\\}/g)].some(m => !keys.includes(m[1]))).map(t => t.name); }"""
    )
    assert unknown == []


# Exports


def test_a_quote_or_comma_in_a_name_stays_inside_its_csv_cell(app):
    a = app().search(qFirst='Jo"hn', qLast="Smith, Jr")
    rows = list(csv.DictReader(io.StringIO(a.export("csv").removeprefix("\ufeff"))))
    assert len(rows) == a.page.evaluate("state.rows.filter(r => r.kind !== 'reference').length")
    assert {r["Search"] for r in rows} == {'First name: Jo"hn, Last name: Smith, Jr'}
    ready = {r["Name"]: r["URL"] for r in rows if not r["Type there"]}
    assert ready == a.urls()


def test_a_spreadsheet_never_reads_an_exported_cell_as_a_formula(app):
    a = app().search(qPhone="+1 305 555 0142", qUsername="@dana")
    rows = list(csv.DictReader(io.StringIO(a.export("csv").removeprefix("\ufeff"))))
    typed = {r["Type there"] for r in rows}
    assert "'+1 305 555 0142" in typed
    assert not [cell for r in rows for cell in r.values() if cell.startswith(("=", "+", "-", "@", "\t"))]
    # Where the comma is for decimals, a spreadsheet starts a new cell at each semicolon instead.
    a.search(phone="", username="", firstName="Dana", lastName="x;=1+1;y")
    text = a.export("csv")
    assert ";'=1+1;y" in text
    assert not [cell for row in csv.reader(io.StringIO(text), delimiter=";") for cell in row if cell.startswith("=")]
    cells = ['x;"=1+1', "x" + chr(9) + '"=1+1', '; @SUM(A1)', ";-cmd|' /c x'!A0"]
    text = "\n".join(a.page.evaluate("cells => cells.map(csvCell)", cells))
    for separator in ";\t":
        assert not [c for row in csv.reader(io.StringIO(text), delimiter=separator) for c in row if c.strip().startswith(("=", "@", "-"))]
    for note in ("two numbers; +1 305 555 0142; @dana_w too", "home; +1 (305) 555-0142 (cell); - great!"):
        assert a.page.evaluate("csvCell", note) == f'"{note}"'
    # Functions have names in other languages, and a cell in another file needs no function.
    for cell in ("+СУММ(A1:A9)", "-KÖPRÜ(A1)", "@LOG10 (A1)", r"+'\\files.example\s\[b.xlsx]S'!A1", "-S!$A$1", "+'file:///b.ods'#$S.A1"):
        assert a.page.evaluate("csvCell", f"x;{cell};y") == f'"x;\'{cell};y"'
    # A link can put 2,000 characters in a field, and an export has a hundred rows and more.
    hostile = ["x" + chr(9) * 1000 + "+" + "a" * 999, "x;+" + "a1" * 999, "x;+a" + "1" * 999 + " " * 999, "x;" + '" ' * 999]
    took = a.page.evaluate("cells => { const start = performance.now(); for (let i = 0; i < 100; i++) cells.forEach(csvCell); return performance.now() - start; }", hostile)
    assert took < 2000
    cells = a.page.evaluate("""["=1+1", "+1", "-1", "@SUM(A1)", "\\t=1", "  =1", "plain", "a=b"].map(csvCell)""")
    assert cells == ['"\'=1+1"', '"\'+1"', '"\'-1"', '"\'@SUM(A1)"', '"\'\t=1"', '"\'  =1"', '"plain"', '"a=b"']


def test_markdown_exports_survive_brackets_and_markup(app):
    a = app().search(qFirst="[x](http://a.example)", qLast="<b>_Cruz_</b>")
    text = a.export("markdown")
    assert r"- First name: \[x\](http://a.example)" in text
    assert r"- Last name: \<b\>\_Cruz\_\</b\>" in text
    links = [line for line in text.splitlines() if line.startswith("- [")]
    assert len(links) == a.page.evaluate("state.rows.filter(r => r.kind !== 'reference').length")
    # The address ends at the first closing bracket, so there can't be another one inside it.
    assert all(line.split("](", 1)[1].split(")", 1)[1].startswith(" (") for line in links)


@pytest.mark.parametrize("zone, offset", [("America/New_York", "-05:00"), ("Asia/Kolkata", "+05:30"), ("UTC", "+00:00")])
def test_every_export_says_what_was_searched_and_when(app, zone, offset):
    a = app(timezone_id=zone)
    a.page.clock.set_fixed_time(datetime.datetime(2026, 1, 15, 12, 0, tzinfo=datetime.timezone.utc))
    a.search(qFirst="Dana", qLast="de la Cruz", qCity="Denver")
    data = json.loads(a.export("json"))
    assert data["search"] == {"firstName": "Dana", "lastName": "de la Cruz", "city": "Denver"}
    assert data["searched"].endswith(offset)
    assert datetime.datetime.fromisoformat(data["searched"]) == datetime.datetime(2026, 1, 15, 12, 0, tzinfo=datetime.timezone.utc)
    assert "First name: Dana, Last name: de la Cruz, City: Denver" in a.export("csv")
    assert data["searched"] in a.export("csv")
    assert f"Searched {data['searched']}" in a.export("markdown")
    assert "- Last name: de la Cruz" in a.export("markdown")


def test_exports_say_which_sources_need_typing(app):
    a = app().search(qFirst="Dana", qLast="Cruz")
    by_name = {r["name"]: r for r in json.loads(a.export("json"))["results"]}
    manual = a.page.evaluate("state.rows.filter(r => r.kind === 'manual').map(r => r.name)")
    assert manual
    assert {n for n, r in by_name.items() if "typeThere" in r} == set(manual)
    assert by_name[manual[0]]["typeThere"] == "Dana Cruz"


def test_exported_files_are_let_go(app):
    a = app(init="""const gone = URL.revokeObjectURL; window.let_go = [];
        URL.revokeObjectURL = u => { let_go.push(u); gone.call(URL, u); };""")
    a.page.clock.install()
    a.search(qUsername="dana")
    a.export("csv")
    a.page.clock.run_for(60000)
    assert len(a.page.evaluate("let_go")) == 1


# Countries


def regions(a):
    """The countries of every row on screen, in order."""
    return a.page.evaluate("state.rows.map(r => r.region || '')")


def test_any_country_shows_everything(app):
    a = app().search(qCompany="Acme")
    assert {"US", "GB", "DE", ""} <= set(regions(a))
    assert a.page.locator("#country").input_value() == ""


def test_choosing_a_country_hides_the_others_and_lists_its_own_first(app):
    a = app().search(qFirst="Dana", qLast="Whitfield", qCompany="Acme")
    a.page.get_by_role("combobox", name="Country").select_option(label="United Kingdom")
    assert set(regions(a)) == {"GB", ""}
    names = a.page.locator("#resultsGrid .category-name").all_inner_texts()
    assert names[0] == a.page.evaluate("toolsDB.international.name")
    assert a.page.locator("#resultsGrid .tool-name").first.inner_text() == "Companies House (UK)"
    assert a.page.evaluate("state.generatedLinks[0].name") == "Companies House (UK)"
    assert "TruePeopleSearch" not in a.urls() and "Facebook Search" in a.page.locator("#resultsGrid").inner_text()
    a.page.get_by_role("combobox", name="Country").select_option(label="United States")
    assert "TruePeopleSearch" in a.urls() and "Companies House (UK)" not in a.urls()


def test_a_country_without_its_own_sources_still_hides_us_ones(app):
    a = app().search(qFirst="Dana", qLast="Whitfield", qCountry="BR")
    assert set(regions(a)) == {""}
    assert a.page.locator("#country").input_value() == "BR"


US_PHONE = {"ThatsThem Phone", "Spy Dialer", "FastPeopleSearch Phone", "USPhonebook Phone", "Phone Validator", "411 Phone",
            "WhitePages Phone", "ReversePhoneLookup"}


@pytest.mark.parametrize("country, own, numbers", [
    ("US", US_PHONE, ["305-555-0142", "1 305 555 0142", "+1 305 555 0142", "001 305 555 0142", "(305) 555-0142 ext. 12"]),
    ("CA", {"Canada411 Phone"}, ["613-555-0142", "+1 613 555 0142", "16135550142"]),
    ("CH", {"search.ch Phone", "local.ch Phone"}, ["+41444121111", "0041 44 412 11 11", "+41 (0)44 412 11 11"]),
    ("NO", {"1881.no Phone"}, ["+47 55 56 55 56"]),
    ("SE", {"Hitta.se Phone"}, ["+46 31 365 00 00"]),
    ("", set(), ["+442079460000", "00442079460000", "020 7946 0000", "+44 (0)20 7946 0000", "+493012345678", "+7 495 123 45 67", "+999 1234567"]),
])
def test_a_phone_number_brings_the_sources_of_its_country(app, country, own, numbers):
    a = app()
    everywhere = {"Carrier Lookup", "NumVerify", "Sync.me", "Zlookup", "PhoneInfoga"}
    for number in numbers:
        rows = a.page.evaluate("""number => {
            const typed = { ...readFields(), phone: number };
            return findRows({ ...state, price: 'all', typed, values: getInputValues(typed) }).filter(r => r.catId === 'phone').map(r => [r.name, r.region || '']);
        }""", number)
        assert {name for name, _ in rows} == own | everywhere, number
        assert {region for _, region in rows} == {country, ""}, number


def test_a_country_picked_by_hand_wins_over_the_number(app):
    a = app().search(qPhone="+41 (0)44 412 11 11")
    assert a.urls()["search.ch Phone"] == "https://search.ch/tel/?was=41444121111"
    a.page.get_by_role("combobox", name="Country").select_option(label="United States")
    assert "USPhonebook Phone" in a.urls() and "search.ch Phone" not in a.urls()
    a.search(phone="044 412 11 11")
    a.page.get_by_role("combobox", name="Country").select_option(label="Switzerland")
    assert a.urls()["search.ch Phone"] == "https://search.ch/tel/?was=0444121111"


def test_every_calling_code_belongs_to_a_country_on_the_list(app):
    known = app().page.evaluate("""() => {
        const all = [...CALLING_CODES.values()].flat();
        return { strangers: all.filter(c => !COUNTRIES.includes(c)), twice: all.filter((c, i) => all.indexOf(c) !== i), none: COUNTRIES.filter(c => !all.includes(c)) };
    }""")
    # What's left without a code of its own is everyone behind +1.
    assert known == {"strangers": [], "twice": [], "none": "AG AI AS BB BM BS CA DM DO GD GU JM KN KY LC MP MS PR SX TC TT US VC VG VI".split()}


def test_a_source_for_several_countries_shows_in_each(app):
    a = app()
    a.page.evaluate("setPrice('all')")
    for country in ("NO", "SE", "FI"):
        a.page.evaluate("country => document.getElementById(state.mode === 'landing' ? 'qCountry' : 'country').value = country", country)
        a.search(**{"qCompany" if a.page.evaluate("state.mode") == "landing" else "company": "Acme"})
        assert "Proff (Nordic)" in a.page.evaluate("state.rows.map(r => r.name)")


def test_every_region_is_a_real_country(app):
    a = app()
    assert a.page.evaluate("""Object.values(toolsDB).flatMap(c => c.tools).filter(t => t.region)
        .flatMap(t => t.region.split(' ')).filter(code => !COUNTRIES.includes(code))""") == []


def test_the_country_is_named_when_it_hides_everything(app):
    a = app().search(qPhone="3055550142", qCountry="GB")
    a.page.locator("#scopeSelect").select_option("people")
    assert "sources for United Kingdom" in a.page.locator("#emptyState").inner_text()
    a.page.get_by_role("button", name="Clear filters").click()
    assert a.page.locator("#country").input_value() == ""
    assert "USPhonebook Phone" in a.urls()


@pytest.mark.parametrize("state, code", [
    ("Florida", "FL"), ("florida", "FL"), ("fl", "FL"), ("FL", "FL"), ("N.Y.", "NY"), ("D.C.", "DC"), ("Washington, D.C.", "DC"),
])
def test_a_state_can_be_spelled_out(app, state, code):
    a = app().search(qFirst="Dana", qLast="Whitfield", qState=state)
    assert a.urls()["USPhonebook"] == "https://www.usphonebook.com/dana-whitfield/" + code


def test_a_region_outside_the_us_reaches_the_maps_and_skips_us_sources(app):
    for country in ("CA", ""):
        a = app().search(qFirst="Dana", qLast="Whitfield", qCity="London", qState="Ontario", qStreet="1 King St", qCountry=country)
        assert "Ontario" in a.urls()["Google Maps"]
        assert "USPhonebook" not in a.urls() and "ThatsThem+State" not in a.urls()
        assert ("TruePeopleSearch" in a.urls()) == (country == "")


@pytest.mark.parametrize("code, chosen", [
    ("GB", "GB"), ("uk", "GB"), ("de", "DE"), ("USA", "US"), ("germany", "DE"), ("United%20Kingdom", "GB"), ("narnia", ""),
    ("St.%20Lucia", "LC"), ("US%20Virgin%20Islands", "VI"), ("Turkey", "TR"), ("Turkiye", "TR"), ("Ivory%20Coast", "CI"),
    ("N/A", ""), ("U/S", ""), ("U.S.", "US"), ("NA", "NA"), ("Myanmar", "MM"), ("The%20Netherlands", "NL"), ("DR%20Congo", "CD"),
])
def test_a_link_can_name_a_country(app, code, chosen):
    a = app(url=URL + "#first=Dana&last=Whitfield&country=" + code)
    a.settle()
    assert a.page.evaluate("state.typed.country") == chosen
    assert a.page.locator("#country").input_value() == chosen
    assert ("doesn't know the country narnia" in " ".join(a.toasts())) == (code == "narnia")


def test_a_countrys_own_sources_come_before_the_rest_even_when_they_need_typing(app):
    a = app().search(qFirst="Dana", qLast="Whitfield", qCompany="Acme", qCountry="DE")
    own = a.page.evaluate('''[...document.querySelectorAll('.category-card')].map(card => [...card.querySelectorAll('.tool-item')]
        .map(item => state.rows.find(r => r.id === item.dataset.id).region?.split(' ').includes('DE') ? 'own' : 'other').join(' '))''')
    assert "own" in own[0] and not [card for card in own if "other own" in card]


# Phones


@pytest.fixture(params=[390, 320])
def phone(app, request):
    return app(viewport={"width": request.param, "height": 740}, has_touch=True)


def overlaps(a, b):
    return a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"] and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"]


def fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_the_start_page_fits_a_phone(phone):
    page = phone.page
    assert fits(page)
    logo = [page.locator(s).bounding_box() for s in (".landing-page .logo-icon", ".logo-text")]
    for control in (page.get_by_role("button", name="About"), page.get_by_role("button", name="Settings"), page.locator("#themeSelectLanding")):
        assert not any(overlaps(control.bounding_box(), box) for box in logo)
    page.locator("#advancedToggle").tap()
    assert page.locator("#qCity").is_visible()
    assert fits(page)
    # The start page hides what sticks out, so its own width says nothing.
    assert page.evaluate("[...document.querySelectorAll('#landingPage *')].filter(e => e.getBoundingClientRect().right > innerWidth).map(e => e.id || e.className)") == []
    page.get_by_role("button", name="Settings").tap()
    assert page.locator("#modal").is_visible()


def test_a_phone_shows_the_search_and_lets_you_change_it(phone):
    page = phone.page
    page.locator("#qFirst").fill("Dana")
    page.locator("#qLast").fill("Whitfield")
    page.get_by_role("button", name="Search OSINT").tap()
    assert page.locator("#searchSummary").inner_text() == "Dana Whitfield"
    assert not page.locator("#lastName").is_visible()
    assert fits(page)
    edit = page.get_by_role("button", name="Edit")
    edit.tap()
    assert edit.get_attribute("aria-expanded") == "true"
    page.locator("#lastName").fill("de la Cruz")
    page.get_by_role("button", name="More fields").tap()
    page.locator("#city").fill("Denver")
    assert fits(page)
    page.locator("#resultsInputs").get_by_role("button", name="Search").tap()
    assert page.locator("#searchSummary").inner_text() == "Dana de la Cruz, Denver"
    assert not page.locator("#lastName").is_visible()
    assert not page.locator("#city").is_visible()
    assert "Dana%20" in phone.urls()["TruePeopleSearch"] or "dana%20" in phone.urls()["TruePeopleSearch"]
    assert page.evaluate("document.activeElement.id") == "resultsHeading"
    assert phone.errors == []


def test_a_long_search_still_fits_a_phone(phone):
    phone.search(qEmail="a.very.long.address.with.no.spaces.at.all.in.it@some-long-company-name.example.com", qFirst="Dana", qLast="W" * 60)
    assert fits(phone.page)
    phone.page.get_by_role("button", name="Edit").tap()
    phone.page.get_by_role("button", name="More fields").tap()
    assert fits(phone.page)
    # The results are still reachable below the open fields.
    phone.page.locator(".tool-name").first.scroll_into_view_if_needed()
    assert phone.page.locator(".tool-name").first.is_visible()


def test_the_results_can_be_reached_on_a_phone_held_sideways(app):
    a = app(viewport={"width": 844, "height": 390}, has_touch=True).search(qFirst="Dana", qLast="Whitfield", qCity="Denver", qState="CO")
    assert a.page.evaluate("document.documentElement.scrollHeight > 2 * innerHeight") and fits(a.page)
    a.page.mouse.wheel(0, 500)
    wait_until(a.page, "scrollY > 300")


def test_long_text_without_spaces_never_widens_a_phone_page(phone):
    phone.search(qEmail="christopher.montgomery@universityhospital.org")
    phone.page.locator("#toolSearch").fill("zzz")
    assert "montgomery" in phone.page.locator("#emptyState").inner_text() and fits(phone.page)
    phone.page.locator("#toolSearch").fill("")
    name = "W" * 60
    add_source(phone, name, "https://forum.example/{email}", "email")
    assert name in phone.page.locator("#sourceStatus").inner_text()
    assert phone.page.evaluate("[...document.querySelectorAll('#modal, #modal *')].filter(e => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === 'auto').length") == 0
    phone.page.evaluate("closeModal(); setWaiting(state.generatedLinks.filter(r => r.name.startsWith('WW')))")
    assert phone.page.locator("#openNextButton").is_visible() and fits(phone.page)


def test_clearing_on_a_phone_opens_the_fields_again(phone):
    phone.search(qUsername="dana_w")
    phone.page.get_by_role("button", name="Clear", exact=True).tap()
    assert phone.page.locator("#searchSummary").inner_text() == "No search yet"
    assert phone.page.locator("#username").is_visible()


def test_wide_screens_keep_the_fields_in_view(app):
    page = app().search(qUsername="dana_w").page
    assert page.locator("#username").is_visible()
    assert not page.get_by_role("button", name="Edit").is_visible()


# Readable text

# Every piece of text on screen that's too faint or too small, and every drawn icon that's too faint. Emoji are skipped:
# they bring their own colors and always sit next to words.
FAINT_OR_SMALL = r"""(() => {
    const parse = c => { const m = c.match(/[\d.]+/g).map(Number); return m.length < 4 ? [...m, 1] : m; };
    const over = (a, b) => [0, 1, 2].map(i => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
    const light = c => {
        const [r, g, b] = c.slice(0, 3).map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const ratio = (a, b) => { const [hi, lo] = [light(a), light(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
    const stops = s => (s.backgroundImage.match(/rgba?\([^)]+\)/g) || []).map(parse);
    const painted = s => s.webkitTextFillColor === 'rgba(0, 0, 0, 0)';
    // What's behind an element. A gradient counts once for each of its colors.
    const behind = el => {
        const chain = [];
        for (let e = el; e; e = e.parentElement) chain.unshift(getComputedStyle(e));
        return chain.reduce((layers, s) => {
            layers = layers.map(l => over(parse(s.backgroundColor), l));
            return stops(s).length && !painted(s) ? layers.flatMap(l => stops(s).map(g => over(g, l))) : layers;
        }, [[255, 255, 255, 1]]);
    };
    const bad = new Set();
    const check = (el, colors, least, size = 99) => {
        const worst = Math.min(...behind(el).flatMap(b => colors.map(c => ratio(over(c, b), b))));
        if (worst < least || size < 12) bad.add(`${el.tagName} #${el.id} .${el.getAttribute('class')} ${worst.toFixed(2)}:1 ${size}px`);
    };
    for (const el of document.querySelectorAll('body *')) {
        if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || el.closest('script, style, .sr-only, symbol')) continue;
        const s = getComputedStyle(el), size = parseFloat(s.fontSize);
        if (el.matches('svg')) { check(el, [parse(s.stroke === 'none' ? s.color : s.stroke)], 3); continue; }
        const words = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('');
        if (/[\p{L}\p{N}]/u.test(words) || el.matches('input:not([type=checkbox]), select')) check(el, painted(s) ? stops(s) : [parse(s.color)], size >= 24 ? 3 : 4.5, size);
        else if (/[▼✕×]/.test(words)) check(el, [parse(s.color)], 3);
        if (el.placeholder) check(el, [parse(getComputedStyle(el, '::placeholder').color)], 4.5, size);
    }
    return [...bad];
})()
"""


@pytest.mark.parametrize("pointed_at", [False, True])
@pytest.mark.parametrize("theme", ["dark", "light", "hacker"])
def test_text_and_icons_stand_out_and_nothing_is_tiny(app, theme, pointed_at):
    page = app().page
    page.add_style_tag(content="*, *::before, *::after { transition: none !important; animation: none !important }")
    page.evaluate("theme => setTheme(theme)", theme)
    if pointed_at:
        # Everything at once, with the same weight in the cascade as the real thing.
        page.evaluate("document.querySelectorAll('style').forEach(s => s.textContent = s.textContent.replaceAll(':hover', ':is(*, .x)'))")
    page.locator("#mainSearchInput").fill("dana@example.com")
    page.locator("#advancedToggle").click()
    assert page.evaluate(FAINT_OR_SMALL) == []
    page.evaluate("list = ['dana', 'sam', 'kim'].map(text => ({ text, chosen: null, edits: {}, typed: null, marks: new Map() })); goTo(1)")
    assert page.evaluate(FAINT_OR_SMALL) == []
    page.evaluate("addSource({ name: 'Mine', url: 'https://a.example/{username}', category: 'social' }); showSettingsModal(); findSources('git')")
    page.evaluate("hideSource('social/GitHub', true)")
    assert page.evaluate(FAINT_OR_SMALL) == []
    page.evaluate("showAboutModal()")
    assert page.evaluate(FAINT_OR_SMALL) == []
    page.evaluate("closeModal(); clearAll(); showResults()")
    assert page.evaluate(FAINT_OR_SMALL) == []
    page.evaluate("list = ['dana', 'sam', 'kim'].map(text => ({ text, chosen: null, edits: {}, typed: null, marks: new Map() })); drawList()")
    page.evaluate("setPrice('all'); ['firstName', 'username', 'domain'].forEach(id => document.getElementById(id).value = 'dana'); runSearch()")
    page.evaluate("toggleExtended(); foldAll(false); setWaiting(state.generatedLinks); toast('Copied', 'success')")
    page.evaluate("[['found', 'a note'], ['nothing', ''], ['blocked', '']].forEach(([verdict, note], i) => setMark(state.rows[i], { opened: new Date(), verdict, note }))")
    assert page.locator(".badge").count() > 100
    assert page.evaluate(FAINT_OR_SMALL) == []
    for menu in ("presetsDropdown", "exportDropdown"):
        page.evaluate("menu => toggleDropdown(menu)", menu)
        assert page.evaluate(FAINT_OR_SMALL) == []
