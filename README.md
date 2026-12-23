# SPECTRE

![License](https://img.shields.io/badge/license-MIT-blue)
![Language](https://img.shields.io/badge/language-JavaScript-yellow)
![Type](https://img.shields.io/badge/type-Web%20App-brightgreen)
![Client-Side](https://img.shields.io/badge/client--side-100%25-success)

<p align="center">
  <a href="https://ko-fi.com/X8K126YVER">
    <img height="42" src="https://storage.ko-fi.com/cdn/kofi2.png?v=3" alt="Buy me a coffee on Ko-fi" />
  </a>
</p>

<p align="center">
  <sub><em>If this project helps you, a coffee helps me keep working on it.</em></sub>
</p>

**OSINT Intelligence Platform.** One web page that turns a name, phone number, email, username or domain into ready-made searches on dozens of open-source intelligence sites. There's no server, no API key and nothing to install.

## Live Demo

**[Launch SPECTRE](https://sysadmindoc.github.io/SPECTRE/)**

Or download `index.html` and open it in any modern browser.

## Features

### People Search
Fill in a name once and get searches on TruePeopleSearch, WhitePages, Spokeo, FastPeopleSearch and more.

### Phone Lookup
Reverse phone searches on FastPeopleSearch, USPhonebook, 411, ThatsThem, Spy Dialer and others.

### Username Enumeration
Open the profile page a username would have on X, Instagram, GitHub, Reddit, TikTok and dozens of other sites, plus links to the tools that check hundreds of sites at once.

### Email Lookup
Cross-reference an email address against breach databases (HaveIBeenPwned), social platforms and email verification services in one click.

### Search the Web
Google, Bing, DuckDuckGo and Brave look for whatever you typed, in quotes: an email, a username, a company, an address, a VIN, a plate or a crypto address. A US or Canadian phone number is searched in the four ways people write it, all at once. Names bring the city and state along when you fill them in.

### Domain Intelligence
- **SSL Certificates:** certificate transparency logs on crt.sh
- **Internet-Connected Devices:** Shodan host lookup
- **DNS Records:** full DNS enumeration (A, MX, TXT, NS, CNAME)
- **WHOIS:** domain registration and ownership data

### Outside the US
Plenty of these sites only cover the United States. Pick a country and the ones that only cover somewhere else go away, with that country's own registries and archives listed first.

A phone number brings its own country. Start it with + or 00 and the calling code, and you get the directories for that place instead of the US-only ones. Ten digits count as American, or Canadian if the area code is. If you type a number the way it's written locally, like 020 7946 0000, pick the country too.

### Honest About What's Filled In
Most sites open with your search already in them. Some only offer a box to type in, so those are marked "Type it there", sit below the others, and copy what you need to paste when you open them. Pages that are just good to know about are folded away under Reference links.

### Open Everything at Once
Open All sends every filled-in search on screen to its own tab. Browsers only let a page open one tab per click until you allow pop-ups for it, so the first time you'll see how many opened, how to allow the rest, and an Open next button that goes through them one at a time.

Profile links have an Archived copies link next to them, for accounts that have been deleted or made private.

### Paste a List
Got a whole list of usernames, numbers or names? Paste up to 50 lines into the main box. SPECTRE works out what each line is, and Previous and Next take you through them. Anything you fill in by hand on the start page, like a state, goes with every line. An export covers the whole list.

### Keep Track of What You Checked
A site you open gets marked with the time. Mark it Found, Nothing or Blocked, add a note if you like, and it all goes into the JSON, CSV or Markdown export. Your search, a pasted list and the marks survive a reload, and they last until you close the tab. A new search starts with fresh marks, so export the ones you want to keep. Clear wipes everything right away. Printing the page, or saving it as a PDF, gives you every result with its full address and marks.

### Add Your Own Sources
Settings takes any `https://` address with a placeholder where the search goes, like `https://example.com/search?q={username}`. It shows up in every search it fits, marked Yours. You can also untick built-in sources you never use. Both are kept in your browser, and you can export them to a file to use on another computer.

### Themes
Dark, Light and Hacker (green terminal).

## Usage

1. Open the [live demo](https://sysadmindoc.github.io/SPECTRE/) or download `index.html`
2. Enter what you know: a name, username, email, phone number or domain
3. Click **Search**, then open the sites you want, or all of them

### Linking to a search

Other tools can open SPECTRE with the search already filled in and run. Put the fields after a `#`:

```
https://sysadmindoc.github.io/SPECTRE/#phone=3055550142
https://sysadmindoc.github.io/SPECTRE/#first=Dana&last=Whitfield&state=FL
```

It takes `first`, `last`, `username`, `email`, `phone`, `city`, `state`, `zip`, `street`, `country`, `company`, `domain`, `ip`, `image`, `vin`, `plate` and `crypto`. Use `q` if you don't know what you've got, and SPECTRE works it out the way the main box does. Browsers never send the part after `#` to the server, so a search passed this way stays on your computer like one you typed.

**Copy link to this search** on the results page makes one of these for you.

`q` also lets you search from the address bar. In Chrome or Edge, add a site search in the browser's search engine settings with this address and a shortcut like `osint`. In Firefox, bookmark it and give the bookmark a keyword.

```
https://sysadmindoc.github.io/SPECTRE/#q=%s
```

Then type `osint`, a space, and whatever you're looking up.

## Technical

- **One HTML file:** the whole app is `index.html`
- **No dependencies:** no npm, no build step, no CDN calls
- **Client-side only:** nothing you type is sent anywhere until you open a search site yourself
- **Works offline:** once downloaded, the page loads with no internet (the searches still open external sites)

### Running the tests

The tests open the page in a headless browser with the network blocked. They need Python, and only matter if you're changing the code:

```
pip install pytest playwright
playwright install chromium firefox
python -m pytest tests
```

### Checking the sources

Sites close, move and get sold. This opens every source once with made-up values and lists the ones that need a look:

```
python tools/check_sources.py
```

It takes about a minute, needs nothing but Python and doesn't change any files. Plenty of sites turn scripts away. Those are listed as blocked, which tells you nothing about how they work in a browser, so open them yourself before removing one. After a full pass, put the date in `SOURCES_CHECKED` near the top of the script in `index.html`. The page shows it, so someone with an old download can tell.

A site can keep your search in the address and still ignore it. This opens every source that comes filled in, with something that's sure to have results, and reads what the page shows:

```
python tools/check_sources.py --browser
```

It takes about ten minutes and needs Playwright (`pip install playwright`, then `playwright install firefox`). The browser stays hidden. Sites that turn it away are listed on their own, and they aren't faults. To look at a few sources, add `--only` with a category or part of a name, or several with commas between them. That works for every check here.

For usernames, there's a second check. Download [`data.json`](https://raw.githubusercontent.com/soxoj/maigret/main/maigret/resources/data.json) from Maigret, and this lists the profile addresses that differ from the ones it uses:

```
python tools/check_sources.py --maigret data.json
```

## Legal Notice

SPECTRE is meant for lawful OSINT research, due diligence and education. Only search for information you're legally allowed to access.

## Credits

[Maigret](https://github.com/soxoj/maigret) by Soxoj keeps a well-tended list of where each site puts its profiles. SPECTRE's username addresses are checked against it, and several come from it. Its license is in [NOTICE](NOTICE).

## License

MIT License
