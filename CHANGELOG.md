# Changelog

## Unreleased

- A link can fill in a search and run it: `index.html#phone=3055550142`, or any of `email`, `username`, `first`, `last`, `city`, `state` and `domain`. The search never leaves the browser.
- The FastPeopleSearch, USPhonebook, 411 and ThatsThem phone searches use the address each site gives a phone number's own page.
- Search terms with quotes or angle brackets no longer break the result links or the copy button.
- Open All opens every search right away, without asking first.
- The keyboard shortcuts (Ctrl+Enter, Ctrl+K, Alt+H) and the Shortcuts page are gone. Enter still searches and Escape still closes a dialog.
- HaveIBeenSold is gone from the breach checks. Its address had been taken over by a gambling site.
- Searches with `&`, `#`, `+`, accents or spaces reach each site exactly as you typed them. Names with a space, like "de la Cruz", get the hyphens that people search sites use in their addresses.
- ImgOps opens with the image filled in. The old address always gave a 404.
- The Search and I'm Feeling Lucky buttons use what's typed in the main box. Before, only Enter did.
- An empty search shows a message and stays where it is.
- Open All says how many tabs your browser let through. If it stopped some, you can open the rest one click at a time, or allow pop-ups and open them together.
- Opening the page no longer contacts Google for fonts, and the sites you open aren't told you came from SPECTRE.
- A new search link in the same tab starts a fresh search. It used to keep the last person's name next to the new phone number.
- Removed 21 sources whose sites are gone, handed over or retired, including PeekYou, Corporation Wiki, KnowEm, Namechecker and Clearbit, plus three listed twice.
- Moved sources open at their new addresses: Lobbying Disclosure, Mozilla Monitor, AirNav Radar, Arkham, Flashpoint, Marginalia, Threads, Emailable, Censys, PayPal.me and the X searches.
- The page shows how many sources it really has.
- About, Settings and the theme menu on the start page can be clicked again. The search block sat on top of them.
- Google Maps, SEC full-text search, Stack Overflow, Chronicling America and the Google resume search open with your search filled in.
- UserSearch, Hunter.io domain search, Email Checker, Redfin, Ahmia, NHTSA's VIN decoder, Bizapedia and DNSlytics open the page where you type it, since their old addresses dropped it on the way. Google Street View and Wayback Availability are gone.
- Everything you type is still there when you go from the start page to the results and back, image addresses and plates included. License plate has a box on the start page too.
- ZIP code does something: it narrows TruePeopleSearch and the map searches, and a map search needs only a street address.
- The Sidebar button, which did nothing but throw an error, is gone.
- A browser that blocks storage no longer stops the page from loading or running a linked search.
- If your browser refuses a copy, SPECTRE says so and shows the text for you to copy. It used to say it worked.
- Filters stay on for the next search, work together, and show which ones are on. You can narrow results to any category or group and get back with All categories. The Active Only filter is gone, since it did nothing.
- Open All, Copy and Export use only the links on screen.
- Sources that need you to type the search in are marked "Type it there", listed below the ones that open filled in, and copy the value for you when you open them. Plain reference links are folded into their own card.
- A search with no matches tells you what you searched for and which filters are on, with a button to clear them.
- Open All no longer stops partway when a username, like one with a `#` in it, can't be part of a site's address.
- Typing in the main box leaves the fields you filled in by hand alone.
- The main box recognizes phone numbers in any format, IP addresses, VINs, Bitcoin and Ethereum addresses, links, image addresses, company names and street addresses. It shows what it took your text for, and you can change it.
- Defanged addresses like `example[.]com` and pasted links work in the main box and in the Domain field.
- Everything on the page works with Tab, Enter and Space, shows where the focus is, and has a name a screen reader can read. Dialogs keep the focus inside and give it back when you close them.
- The Advanced panel no longer cuts off its last row on a narrow screen.
- `tools/check_sources.py` opens every source once and lists the ones that died, moved, dropped the search or changed hands.
