"""Open every source in index.html once and say which ones need a look.

    python tools/check_sources.py                 check them all
    python tools/check_sources.py --only email    one category, or part of a source's name
    python tools/check_sources.py --maigret data.json
                                                  compare username addresses with Maigret's, without opening anything

Maigret's site list is at https://github.com/soxoj/maigret, in maigret/resources/data.json.

Run it by hand before a release. It changes nothing. Each source gets one request with made-up values, and only the
first part of the page is read. A site that refuses scripts is listed as blocked, which says nothing about whether it
works in a browser. Google and .onion addresses are skipped.

Exits with 1 when something looks dead, moved, taken over or without its search, or when there were only errors or no answer.
"""
import argparse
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
    "cryptoAddress": "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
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
        elif entry := re.search(r'\{ name: "([^"]+)", url: "([^"]+)", badge: "\w+", fields: \[([^\]]*)\]', line):
            yield {"category": category, "name": entry[1], "template": entry[2]}


def fill(template):
    def value(match):
        text = VALUES[match[1]]
        return urllib.parse.quote(re.sub(r"\s+", "-", text) if match[2] else text, safe="!*'()")

    return re.sub(r"\{(\w+)(\|slug)?\}", value, template)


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


def check(source):
    url = fill(source["template"])
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if host.endswith(".onion") or re.search(r"(^|\.)google\.\w+", host):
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
    parser.add_argument("--only", help="a category's id, or part of a source's name")
    parser.add_argument("--maigret", metavar="FILE", help="a downloaded copy of Maigret's data.json")
    options = parser.parse_args()
    only = (options.only or "").lower()
    chosen = [s for s in sources() if not only or only == s["category"] or only in s["name"].lower()]
    if not chosen:
        sys.exit(f"Nothing in index.html matches {options.only!r}.")
    if options.maigret:
        return compare(chosen, options.maigret)

    results = {}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for source, (verdict, detail) in zip(chosen, pool.map(check_in_time, chosen)):
            results.setdefault(verdict, []).append((source, detail))

    for verdict in ORDER:
        found = results.get(verdict, [])
        if found and verdict not in ("fine", "skipped"):
            print(f"\n{verdict.upper()} ({len(found)})")
            for source, detail in found:
                print(f"  {source['category']:<14}{source['name']:<28}{detail}")
    print("\n" + ", ".join(f"{len(results[v])} {v}" for v in ORDER if v in results) + f", {len(chosen)} in all")
    failed = results.keys() - {"skipped"}
    if failed == {"no answer"}:
        sys.exit("Nothing answered. Is this computer online?")
    if failed and failed <= {"no answer", "error"}:
        sys.exit("Only errors came back, so nothing was checked.")
    sys.exit(any(v in results for v in NEEDS_A_LOOK))


if __name__ == "__main__":
    main()
