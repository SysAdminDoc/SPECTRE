"""Open every source in index.html once and say which ones need a look.

    python tools/check_sources.py                 check them all
    python tools/check_sources.py --only email    one category, or part of a source's name (or several, with commas)
    python tools/check_sources.py --browser       open the ones with the search filled in, and see if the page used it
    python tools/check_sources.py --maigret data.json
                                                  compare username addresses with Maigret's, without opening anything

Maigret's site list is at https://github.com/soxoj/maigret, in maigret/resources/data.json.

Run it by hand before a release. It changes nothing. Each source gets one request with made-up values, and only the
first part of the page is read. A site that refuses scripts is listed as blocked, which says nothing about whether it
works in a browser. Google and .onion addresses are skipped.

A page can keep the search in its address and still ignore it. --browser finds those: it opens each one in headless
Firefox with a value that has results, and reads what's on screen. It takes about ten minutes and needs Playwright:

    pip install playwright
    playwright install firefox

Exits with 1 when something looks dead, moved, taken over or without its search, or when there were only errors or no answer.
"""
import argparse
import asyncio
import concurrent.futures
import html
import http.client
import json
import pathlib
import queue
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

INDEX = pathlib.Path(__file__).resolve().parent.parent / "index.html"
AGENT = "Mozilla/5.0 (compatible; link-check)"

# Reserved for documentation and tests, or public by nature.
VALUES = {
    "first": "john", "last": "smith", "First": "John", "Last": "Smith", "firstName": "john", "lastName": "smith",
    "username": "test", "email": "test@example.com", "phone": "202-555-0142", "phoneClean": "2025550142",
    "phoneDash": "202-555-0142", "city": "Washington", "state": "DC", "streetAddress": "1600 Pennsylvania Ave NW",
    "zip": "20500", "country": "us", "company": "Example", "domain": "example.com", "ip": "8.8.8.8",
    "imageUrl": "https://www.python.org/static/img/python-logo.png", "vin": "1M8GDM9AXKP042788", "licensePlate": "ABC1234",
    "cryptoAddress": "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa", "words": "john smith", "near": "",
}
SUSPICIOUS = re.compile(
    r"domain update|(domain|website|name)\b[^|]*\bfor sale|buy this domain|parked|expired|suspended|retired|discontinued"
    r"|shut(ting)? down|no longer available|casino|slot|togel|betting|gambl", re.I)
BOT_CHECK = re.compile(r"captcha|botcheck|unblock\.|/errors?/|errpage|perfdrive|challenge|just a moment|are you a (ro)?bot|access denied", re.I)
NEEDS_A_LOOK = ("dead", "suspicious", "moved", "search lost")
LONGEST = 45  # seconds for one source, second resolver included
ORDER = NEEDS_A_LOOK + ("no such page or user", "error", "no answer", "blocked", "skipped", "fine")


def sources():
    category = None
    for line in INDEX.read_text(encoding="utf-8").splitlines():
        if start := re.match(r"    (\w+): \{$", line):
            category = start[1]
        elif entry := re.search(r'\{ name: "([^"]+)", url: "([^"]+)", badge: "\w+", fields: \[([^\]]*)\](?:, region: "([^"]+)")?', line):
            yield {"category": category, "name": entry[1], "template": entry[2], "region": (entry[4] or "").split(" ")[0]}


def fill(template, values=VALUES):
    def value(match):
        text = values[match[1]]
        quoted = urllib.parse.quote(re.sub(r"\s+", "-", text) if match[2] == "|slug" else text, safe="!*'()")
        if match[2] == "|joined":
            return "".join(re.findall(r"[^\W_]+", text)).lower()
        return urllib.parse.quote(quoted) if match[2] == "|twice" else quoted

    return re.sub(r"\{(\w+)(\|slug|\|twice|\|joined)?\}", value, template)


def site(url):
    """The part of the host name someone registers: www.example.co.uk becomes example.co.uk."""
    labels = (urllib.parse.urlsplit(url).hostname or "").split(".")
    short = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in ("co", "com", "gov", "gob", "org", "ac", "net", "gouv")
    return ".".join(labels[-3 if short else -2:])


def resolves_elsewhere(host):
    """Ask a public resolver, in case the local one blocks the name."""
    query = "https://cloudflare-dns.com/dns-query?" + urllib.parse.urlencode({"name": host, "type": "A"})
    request = urllib.request.Request(query, headers={"Accept": "application/dns-json", "User-Agent": AGENT})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            found = [a["data"] for a in json.load(answer).get("Answer", []) if a["type"] == 1]
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return bool(found) and not all(a.startswith(("127.", "0.")) for a in found)


def first_part(page):
    """Enough to find the title. The timeout only covers one read at a time, and some sites send a page a few bytes a minute."""
    body, deadline = b"", time.monotonic() + 15
    while len(body) < 65536 and time.monotonic() < deadline and (chunk := page.read1(16384)):
        body += chunk
    return body


def skipped(url):
    host = urllib.parse.urlsplit(url).hostname or ""
    return host.endswith(".onion") or bool(re.search(r"(^|\.)google\.\w+", host))


def check(source):
    url = fill(source["template"])
    host = urllib.parse.urlsplit(url).hostname or ""
    if skipped(url):
        return "skipped", ""
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "text/html,*/*", "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(request, timeout=15) as page:
            final, body = page.url, first_part(page)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 429):
            return "blocked", str(error.code)
        if error.code in (404, 410):
            # Many profile pages answer 404 for a name nobody took.
            return ("no such page or user" if "{username" in source["template"] else "dead"), str(error.code)
        return "error", str(error.code)
    except urllib.error.URLError as error:
        if not isinstance(error.reason, socket.gaierror):
            return "error" if isinstance(error.reason, ssl.SSLError) else "no answer", str(error.reason)
        elsewhere = resolves_elsewhere(host)
        if elsewhere is None:
            return "no answer", "no such name here, and the second resolver didn't answer"
        return ("no answer", "blocked by the local resolver") if elsewhere else ("dead", "no such name")
    except (ssl.SSLError, ValueError, http.client.HTTPException) as error:
        return "error", str(error) or type(error).__name__
    except OSError as error:
        return "no answer", str(error) or type(error).__name__

    title = re.search(rb"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    title = " ".join(html.unescape(title[1].decode("utf-8", "replace")).split()) if title else ""
    if BOT_CHECK.search(title) or (final != url and BOT_CHECK.search(final)):
        return "blocked", "bot check"
    if SUSPICIOUS.search(title):
        return "suspicious", f"titled {title[:80]!r}"
    if site(final) != site(url):
        return "moved", final[:140]
    return ("fine", "") if final == url or kept(source["template"], final) else ("search lost", final[:140])


def words(text):
    # Twice, for an address inside an address.
    return re.findall(r"[^\W_]+", urllib.parse.unquote(urllib.parse.unquote(text)).lower())


def kept(template, final):
    """Whether everything filled in is still in the address. A site may move it around (/dns-lookup/example.com to /com/example),
    run it together (john-smith to johnsmith) or add to it (example to exampleinc, a 1 before a phone number)."""
    typed = [word for value in dict.fromkeys(fill(p).lower() for p in re.findall(r"\{[^}]+\}", template)) for word in words(value)]
    typed = [word for word in typed if len(word) != 2 or word.isdigit()] or typed  # DC may come back as District of Columbia
    left = words(final)
    if len(typed) > 1 and "".join(typed) in "".join(left):
        return True
    for word in typed:
        found = next((w for w in left if w.startswith(word) or (len(word) > 6 and word in w)), None)
        if found is None:
            return False
        left.remove(found)
    return True


def check_in_time(source):
    """A site can send its headers or a redirect one byte at a time for as long as it likes. Those threads are left behind."""
    answer = queue.SimpleQueue()
    threading.Thread(target=lambda: answer.put(check(source)), daemon=True).start()
    try:
        return answer.get(timeout=LONGEST)
    except queue.Empty:
        return "no answer", f"nothing complete in {LONGEST} seconds"


# What --browser searches for. Each has results on a site that works, so a page that shows none didn't search.
KNOWN = VALUES | {
    "phone": "202-456-1111", "phoneClean": "2024561111", "phoneDash": "202-456-1111", "company": "Boeing", "domain": "wikipedia.org",
    "cryptoAddress": "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045",
}
KNOWN_IN = {
    "GB": {"company": "Tesco"}, "FR": {"company": "Renault"},
    "CA": {"phoneClean": "4163922489"}, "CH": {"phoneClean": "41316322111"}, "NO": {"phoneClean": "55565556"}, "SE": {"phoneClean": "0313650000"},
}
KNOWN_FOR = {"Wallet Explorer": {"cryptoAddress": VALUES["cryptoAddress"]}}
TURNED_AWAY = re.compile(
    r"captcha|(you are|you're|are you) (a |not a )?(human|robot|bot)|unusual (traffic|activity)|access (is |to this page )?(denied|has been denied)"
    r"|checking your browser|security (check|verification)|(just a|one) moment|pardon our interruption|press (&|and) hold|too many requests"
    r"|request (was |has been )?(blocked|rejected|unsuccessful)|(you have been|been|is) blocked|javascript and cookies|not available in your (country|region)", re.I)
SIGN_IN = re.compile(r"/(log-?in|sign-?in|auth|account/begin|checkpoint|uas|onboarding)\b|^(log|sign) ?in\b|\| (log|sign) ?in$", re.I)
FOUND_NOTHING = re.compile(
    r"\bno (\w+ )?(results?|matches|match|records?|entries|documents?|hits|items|listings?)\b|(?<![\d.,])0 (\w+ )?(results?|matches|records?|hits|items)\b"
    r"|nothing (was )?found|(did not|didn't|could not|couldn't|unable to) (\w+ )?(match|return|find)|\bnot found\b|aucun r.sultat", re.I)
# What someone looking at the page would see: its text, the parts of it that components keep to themselves, and what's in its boxes.
READ_PAGE = """() => {
    const parts = root => [...root.querySelectorAll('*')].filter(e => e.shadowRoot).flatMap(e =>
        [...e.shadowRoot.children].filter(c => !/^(STYLE|SCRIPT|LINK|TEMPLATE)$/.test(c.tagName)).map(c => c.innerText || '').concat(parts(e.shadowRoot)));
    return {
        title: document.title, text: [document.body?.innerText || '', ...parts(document)].join('\\n').slice(0, 400000),
        boxes: [...document.querySelectorAll('input:not([type=hidden]), textarea')].map(i => i.value).join('\\n'),
        images: [...document.images].map(i => i.src).join('\\n').slice(0, 400000)
    };
}"""
PAGE_ORDER = ("search missing from the page", "page found nothing", "answered 404", "refused the check", "no answer", "fine")
SETTLED, PATIENCE = 6, 20  # seconds: a page may drop the search a moment after it loads, and another may need this long to answer


def traces(template, values):
    """One pattern for each thing that was filled in, loose enough for how sites write it back."""
    keys = set(re.findall(r"\{(\w+)", template))
    where = keys & {"city", "state", "zip", "country"}
    patterns = []
    for text in dict.fromkeys(values[key].lower() for key in sorted((keys - where or where) - {"near"})):
        if "imageUrl" in keys:
            patterns.append("python")  # they make their own copy of the picture, and say what's in it
        elif "cryptoAddress" in keys:
            patterns.append(re.escape(text[:6]))  # 0xd8dA...6045
        elif "ip" in keys:
            patterns.append(re.escape(text.rsplit(".", 1)[0]) + r"\.\d")  # a registry answers with the network: 8.8.8.0
        elif text == "dc":
            patterns.append(r"\bDC\b|district of columbia")
        elif keys & {"phone", "phoneClean", "phoneDash"}:
            patterns.append(r"\D{0,3}".join(re.sub(r"\D", "", text)[-7:]))  # 41316322111 comes back as 031 632 21 11
        else:
            patterns.append(r"(?<!\w)" + re.escape(text) + r"(?!\w)")
    return [re.compile(p, re.I) for p in dict.fromkeys(patterns)]


def judge(seen, patterns):
    """What a page did with the search, from what's on screen."""
    screen = "\n".join((seen["title"], seen["text"], seen["boxes"], seen["images"]))
    if not all(p.search(screen) for p in patterns):
        return "search missing from the page", f"titled {seen['title'][:80]!r}"
    # The site took the plus sign or the %20 between two words for part of the name.
    if misread := re.search(r"^\W*[a-z]+(\+|%20)[a-z]+", seen["title"] + "\n" + seen["boxes"], re.I | re.M):
        return "search missing from the page", f"searched for {misread[0].strip()}"
    # A list of results repeats the search, or part of it (Smith J). A page that found nothing says it once or twice.
    nothing = FOUND_NOTHING.search(seen["text"])
    if nothing and max(len(p.findall(seen["text"])) for p in patterns) < 5:
        around = seen["text"][max(0, nothing.start() - 40):nothing.end() + 40]
        return "page found nothing", " ".join(around.split())
    return "fine", ""


async def open_page(browser, source):
    values = KNOWN | KNOWN_IN.get(source["region"], {}) | KNOWN_FOR.get(source["name"], {})
    patterns = traces(source["template"], values)
    context = await browser.new_context(locale="en-US", viewport={"width": 1280, "height": 900})
    try:
        page = await context.new_page()
        answer = await page.goto(fill(source["template"], values), wait_until="commit", timeout=25000)
        status, verdict, detail, started = answer.status if answer else 200, "no answer", "", time.monotonic()
        while (waited := time.monotonic() - started) < PATIENCE:
            await page.wait_for_timeout(1000)
            try:
                seen = await page.evaluate(READ_PAGE)
            except Exception:  # it moved on to another page while being read
                continue
            verdict, detail = judge(seen, patterns)
            if verdict == "fine" and waited > SETTLED and all(p.search(seen["text"]) for p in patterns):
                break
        if verdict in ("fine", "no answer"):
            return verdict, detail
        # The rest of these only matter once the page didn't do its job. Plenty of working pages mention a captcha.
        if status in (401, 403, 429, 503) or TURNED_AWAY.search(seen["title"] + "\n" + seen["text"][:3000]) or BOT_CHECK.search(page.url):
            return "refused the check", str(status)
        if SIGN_IN.search(urllib.parse.urlsplit(page.url).path) or SIGN_IN.search(seen["title"]):
            return "refused the check", "wants an account"
        if len(seen["text"].strip()) < 200:
            return "refused the check", "an empty page"
        if status in (404, 410):
            return "answered 404", "gone, or this value isn't listed there"  # search.ch does that for a number nobody has
        return ("no answer", str(status)) if status >= 400 else (verdict, detail)
    finally:
        await context.close()


async def check_pages(chosen):
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError:
        sys.exit("--browser needs Playwright: pip install playwright, then playwright install firefox")
    results, waiting = {}, list(enumerate(chosen))
    async with async_playwright() as playwright:
        async def work():
            browser = None
            while waiting:
                place, source = waiting.pop(0)
                try:
                    if not browser or not browser.is_connected():
                        browser = await playwright.firefox.launch(headless=True)
                    results[place] = await asyncio.wait_for(open_page(browser, source), LONGEST + 15)
                except TimeoutError:
                    results[place] = "no answer", "took too long"
                    await stop(browser)  # whatever held it up may hold up the next one too
                except Error as error:
                    results[place] = "no answer", str(error).splitlines()[0][:120]
                verdict, detail = results[place]
                print(f"{verdict:<30}{source['category']:<14}{source['name']:<28}{detail}", flush=True)
            await stop(browser)

        async def stop(browser):
            try:
                await asyncio.wait_for(browser.close(), 10)
            except (TimeoutError, Error, AttributeError):
                pass

        await asyncio.gather(*(work() for _ in range(4)))
    return [results[place] for place in range(len(chosen))]


def compare(chosen, path):
    """Print the username sources that Maigret reaches at another address, or has switched off."""
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        sys.exit(f"Can't read {path}: {error}")
    if not isinstance(data, dict) or not {"sites", "engines"} <= data.keys():
        sys.exit(f"{path} isn't Maigret's data.json.")

    def tidy(url):
        return re.sub(r"^https?://(www\.)?", "", url).rstrip("/").lower()

    def host(url):
        return re.sub(r"^\{username\}\.", "", tidy(url)).split("/")[0]

    known = {}
    for name, entry in data["sites"].items():
        url = entry.get("url") or data["engines"].get(entry.get("engine"), {}).get("site", {}).get("url", "")
        url = url.replace("{urlMain}", entry.get("urlMain", "")).replace("{urlSubpath}", entry.get("urlSubpath", ""))
        known.setdefault(host(url), []).append((name, url, entry.get("disabled", False)))

    same = 0
    for source in (s for s in chosen if "{username}" in s["template"]):
        entries = known.get(host(source["template"]), [])
        match = [e for e in entries if tidy(e[1]) == tidy(source["template"])]
        if any(not e[2] for e in match):
            same += 1
        elif match:
            print(f"  {source['name']:<28}switched off in Maigret")
        elif entries:
            print(f"  {source['name']:<28}{source['template']}\n{'':<30}{entries[0][1]}{' (switched off)' if entries[0][2] else ''}")
        else:
            print(f"  {source['name']:<28}not in Maigret")
    print(f"\n{same} the same")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="a category's id, or part of a source's name (or several, with commas)")
    parser.add_argument("--browser", action="store_true", help="open the filled-in ones in Firefox and see if the page used the search")
    parser.add_argument("--maigret", metavar="FILE", help="a downloaded copy of Maigret's data.json")
    options = parser.parse_args()
    only = [part.strip().lower() for part in (options.only or "").split(",") if part.strip()]
    chosen = [s for s in sources() if not only or any(o == s["category"] or o in s["name"].lower() for o in only)]
    if not chosen:
        sys.exit(f"Nothing in index.html matches {options.only!r}.")
    if options.maigret:
        return compare(chosen, options.maigret)
    if options.browser:
        # A profile that isn't there is a normal answer, so usernames are left to the other two checks.
        chosen = [s for s in chosen if "{" in s["template"] and "{username" not in s["template"] and not skipped(s["template"])]
        if not chosen:
            sys.exit("None of those open with the search filled in.")

    results = {}
    if options.browser:
        for source, (verdict, detail) in zip(chosen, asyncio.run(check_pages(chosen))):
            results.setdefault(verdict, []).append((source, detail))
    else:
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for source, (verdict, detail) in zip(chosen, pool.map(check_in_time, chosen)):
                results.setdefault(verdict, []).append((source, detail))

    order = PAGE_ORDER if options.browser else ORDER
    for verdict in order:
        found = results.get(verdict, [])
        if found and verdict not in ("fine", "skipped"):
            print(f"\n{verdict.upper()} ({len(found)})")
            for source, detail in found:
                print(f"  {source['category']:<14}{source['name']:<28}{detail}")
    print("\n" + ", ".join(f"{len(results[v])} {v}" for v in order if v in results) + f", {len(chosen)} in all")
    failed = results.keys() - {"skipped"}
    if failed == {"no answer"}:
        sys.exit("Nothing answered. Is this computer online?")
    if failed and failed <= {"no answer", "error"}:
        sys.exit("Only errors came back, so nothing was checked.")
    sys.exit(any(v in results for v in (PAGE_ORDER[:2] if options.browser else NEEDS_A_LOOK)))


if __name__ == "__main__":
    main()
