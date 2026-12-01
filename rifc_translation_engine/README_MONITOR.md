# Recruitment monitor

Reads public announcements (roster decisions, options declined or exercised, releases, departures, loans, signings),
connects them to players **already in this database**, and keeps a recruitment inbox. (The Daily Brief page was removed in the Scout Search version; the scheduled job still writes the brief file.) It adds three
pages to the app and a small background scan. It does not retrain or change the translation model, its benchmarks, any
dataset use level, any player ID, note or shortlist entry. It contacts no player, agent or club; it only reads public pages.

## Where it is in the app
* **Recruitment Inbox** (Recruitment menu): every announcement, filterable by league, position, age, announcement type,
  shortlist, data freshness, match status and review status (New, Review, Monitor, Pass). Select a row to see three
  separate blocks: **The source confirms**, **Our database records** (with season and export dates), **The system infers**.
  Buttons: save a decision and note, open the player profile, add to the shortlist (the existing shortlist and roles),
  answer an uncertain match, read one pasted announcement link, export CSV.
* **Daily Brief file** (no page since the Scout Search version): what is new or changed since the previous brief, saved in
  `RIFC Translation Engine/data/briefs/` when the scheduled job runs.
* **Monitor Status** (Admin menu): every source with its last result and failures, player coverage, scan history, the
  automatic schedule, AI status and the log.

## What runs by itself
1. In the app, press **Scan now** on the Recruitment Inbox page. Starting the app does not scan or install anything.
2. Optionally, a daily scan at a time you choose (default 07:15) using macOS launchd. Not set up by `start.command`; turn it on from the Monitor Status page or with `python -m engine.monitor schedule install`. Some managed Macs block scheduled jobs, so it is off unless you ask for it.
   Or: Monitor Status > Automatic daily scan, or `python -m engine.monitor schedule install`.
   **Does the Mac need to be awake?** The job runs while you are logged in. If the Mac is asleep at the set time, launchd
   runs it when the Mac wakes. If the Mac is off, it runs at your next login. It does not run at a logged-out login
   window. The app does not need to be open.
3. Each scan: reads the sources, stores each announcement with its link, date and the time we found it, matches names to
   existing player IDs, groups repeats into one event, updates the inbox, writes the brief, and sends a macOS
   notification if there is something to review or a source is failing.

Command line (same code): `python -m engine.monitor run | scan | brief | status | sources | link URL | export file.csv | schedule install|remove|status`.
Use the app's own Python: `"$HOME/RIFC Translation Engine/.venv/bin/python"` with `RIFC_TE_HOME="$HOME/RIFC Translation Engine"` set.

## Sources (and what was actually verified)
Default sources, all read within their robots.txt rules, headlines and short excerpts only:
* USL Championship and USL League One official news feeds (RSS) and their article pages. Verified live on 20 Nov 2026.
* MLSsoccer.com news (page list). Verified live on 20 Nov 2026.
* TopDrawerSoccer men's college soccer (page list). Verified live on 20 Nov 2026.
* MLS NEXT Pro news (mlsnextpro.com). **Not verified**: the build environment could not reach this host. If it fails on your
  Mac it shows as failed on Monitor Status; add the right feed address in `monitor_sources.json`.
* The USL "Transaction Tracker" page is not used: it is out of date (its newest entry has no year and is years old).
* **Google News is off by default.** It would add wide headline coverage, but its robots.txt disallows automated clients and its
  feed notice limits it to personal feed readers. Turn it on only if you accept that: `"google_news": {"enabled": true}` in
  `monitor_config.json`. Its links hide the article text, so those items are headline level only.

A source that fails, is blocked by robots.txt, or returns a page it cannot read is shown with the reason, counted in a row, and
listed in the brief. Retries use backoff for temporary errors only; a refusal is never retried or worked around.

Add club or other feeds without code, in `RIFC Translation Engine/data/monitor_sources.json`:
```json
{"sources": [{"id": "my_club", "name": "Club news", "kind": "rss", "url": "https://example.com/news.rss", "league_hint": "USL League One"}],
 "disable": ["tds_college_men"]}
```
`kind` is `rss` or `html_links` (with `link_include`, a regex the link path must match). Club names that the news spells differently
from the database can be added in `club_aliases.json` as `{"news spelling": "database spelling"}`.

## How names are matched (and what is never done)
* The database spells names the Wyscout way ("B. Diene"); news spells them in full. A link needs **a compatible name and a club
  that appears in that player's recorded history and only one such candidate**. A similar name alone never links anyone.
* Anything ambiguous goes to the review queue ("Match needs review"): two players fit, the club only partly agrees, only his old
  history agrees, or the player's own identity is flagged in Identity Review. You answer once; the answer is remembered for every
  later scan (same name at the same club).
* Players not in the database stay **news leads**: no statistics are shown or invented. College players and MLS first-team
  players are leads (this database holds only USL Championship, USL League One and MLS NEXT Pro).
* Datasets follow your existing use levels: excluded datasets are not used; "Profiles and discovery only" seasons are used to
  recognise players (and are labelled as partial) but never to train anything.

## What it does not claim
* A departure, declined option or "out of contract" does **not** establish that a player is a free agent, affordable, interested
  or eligible to sign. The brief and inbox say this each time. A signing, extension or exercised option is an availability update,
  shown as a lead only for players you follow (shortlist, club verification, or status Monitor).
* **Review priority is a reading order, not a fit rating.** No RIFC needs are configured in this app, so none are invented. The
  factors are listed on every item: shortlist, announcement type, minutes, validated projections at Medium or High confidence,
  Championship percentile, and data freshness. An announcement older than the player's latest record is down-weighted and labelled.
* Names are read from sentences by pattern. Every item keeps the sentence it came from; check the wording before acting.

## AI (optional, off)
Nothing uses AI by default. Fetching, matching, filtering and ranking are ordinary code. An optional reader for articles the
pattern reader cannot parse exists, but it needs `ai.enabled` and `ANTHROPIC_API_KEY` (an API key bills per use and is separate
from a Claude subscription) and prices you enter yourself; it caches every answer, limits calls per scan and a monthly dollar
cap, and discards any name that is not word for word in the article. It was tested with a stand-in service, not live.

## Your data and upgrades
* The monitor adds tables (names starting `rm_`) to `data/engine.duckdb`, referring to existing player IDs only. The first time,
  your database is copied to `backups/pre_monitor_<time>/` before anything is added.
* Your inbox decisions, notes, match answers, scans, source state, briefs and settings are carried through app upgrades by the
  launcher, and the upgrade's own checks verify them.
* A shortlist added from the inbox uses the same shortlist as the rest of the app.
* If the app has to rebuild the database from the raw files (rare; it moves the old file aside, never deletes it), decisions
  in the old file are not copied back. That already applies to your shortlist and notes today.

## Tests
`python -m pytest -q tests/test_monitor.py` (offline, fake internet, controlled players; plus one run over the real release
database proving the engine's tables are unchanged). `python tests/smoke_ui.py` clicks through every page including the new ones.


---

# Wider coverage: club directory, page watching, trackers (added 20 Nov 2026)

## Before you install anything: what it costs and whether the Mac must stay awake
Nothing here is switched on by default and nothing is installed without you saying yes.
* **Money:** none. changedetection.io is free, open-source software. There is no account, no subscription and no cloud service.
* **Disk and time to install:** about 550 MB in its own folder (`RIFC Translation Engine/.venv-watch`), a few minutes once.
* **It is not a background service.** It starts when a scan starts, checks each watched page once (one page at a time, about one per
  second), and stops when the scan ends. No web address stays open. A full scan of ~45 pages takes a few minutes of your computer's time.
* **Does the Mac need to stay awake?** Only while a scan runs, exactly like the scan itself. If the Mac is asleep at the scheduled time, the
  scan runs when it wakes; if it is off, at your next login. It checks nothing while the Mac sleeps or is off, so it sees a roster
  change at the next scan after the Mac is awake, never at the moment it happens. If you want checks while the lid is closed, you would
  need a computer that stays on (not set up here, and not required).
* **What it sends:** requests to public club and league pages, identifying itself as `RIFC-recruitment-monitor`. changedetection.io
  normally contacts its maker once a day with an install ID and the number of watches; that is **switched off** in every run.
* **Install, when you are ready:** `python -m engine.monitor watch setup` (it prints this same explanation and asks first). Remove it any
  time by deleting the `.venv-watch` folder and running `watch off`.

## What was added
1. **A club directory** (`engine/monitor/club_directory.json`, shown on Monitor Status > Coverage by club): every *current* USL Championship
   (25) and USL League One (17) club, read from the leagues' own club pages, plus the clubs the leagues list as joining later (2 and 3) kept
   apart; and 31 MLS NEXT Pro clubs from your database. For each club it records the official website, the league-hosted News and Roster pages,
   and **what was actually verified and when**. Verified live on 20 Nov 2026: all 42 league-hosted News pages (one of the leagues' own links was
   broken, Brooklyn FC's, and the corrected address was verified). **Not verified:** the 42 club websites (not reachable from the build
   environment), and every MLS NEXT Pro club URL (none is known, so none is invented).
2. **`python -m engine.monitor directory verify`** (run it on your Mac): fetches each club website within its robots.txt rules, finds its news
   page, roster page and feed, checks whether the roster is readable, and saves the results in your database. `directory discover` does the same
   for MLS NEXT Pro club websites if mlsnextpro.com is reachable. Add or correct a club by hand in `data/club_sources.json`.
3. **Page watching with changedetection.io**, only for pages that are verified readable and permitted by robots.txt: each club's league-hosted
   News page, the two leagues' **Transactions** pages (56 and 105 items deep, far more than the 20-item feeds), and any club news or roster page that
   `directory verify` finds readable. Only the relevant section is watched (menus, ads, cookie banners and footers are removed; timestamps,
   counters and "ago" text are ignored). Existing feeds are unchanged and still used.
4. **How a detected change is used.** A changed news page is read with the normal article reader (same extraction, identity matching and inbox).
   A changed roster page is compared as a *set of player names*: only a name appearing or vanishing counts, and a page that suddenly lists
   far fewer or more names is reported as a layout problem, never as departures.
5. **Roster-page changes are UNCONFIRMED.** They enter the inbox with Basis = "UNCONFIRMED", can never rank High, appear in the brief only for
   players you follow and in their own section, and become "Supported" only when a club or league announcement about the same player (within
   45 days either side) exists. A tracker entry alone makes it "Cross-checked", never confirmed.
6. **Independent trackers as cross-checks:** the Beyond the Ninety Substack feed (an independent writer) is configured, flagged `tracker`, and its
   entries are stored as "Tracker (cross-check)" with their source link and a reliability note. **It is unverified**: the host was not reachable
   from the build environment. The league Transactions pages are official, so they count as announcements, not as independent trackers.
7. **Coverage by club** (Monitor Status): per club, what is configured and verified, last successful check, failing watches, and what is missing.
   It is a list of what we can see, not a claim of completeness.

## What is NOT covered (said plainly)
* **The 42 league-hosted roster pages cannot be read:** they build the player list with JavaScript (an Opta widget). A plain fetch sees no
  players. Reading them would need a browser backend (changedetection.io supports one) and access to the widget's data host; neither is installed
  or tested. They show as "league roster page: unreadable" in the coverage table.
* Club-website roster pages: unknown until you run `directory verify`; some will be JavaScript-drawn too.
* MLS NEXT Pro club pages, college, and any club not listed by the leagues.
* A page watch cannot tell a signing from a typo: that is why its changes are labelled unconfirmed.
* The first check of a page only records its current state (a baseline); changes are reported from the second check on. The two Transactions
  pages are the exception: their current items are read once at the first check.

## Fixed in this version (found by auditing three areas)
* **Corrections:** if an article is edited so that a player disappears, or "declined" becomes "exercised", the old event is marked WITHDRAWN
  (kept, never deleted, your decision stays), linked to the new one, kept out of the brief except once under "Corrections", and explicit
  correction notices in the text are flagged.
* **Article health:** an announcement that could not be read is retried on a back-off (2, 6, 24, 48, 72, 96 hours), then given up on and
  reported; an article that was read but yielded no players is reported; both appear in the brief and on Monitor Status instead of being silent.
* **Morning brief:** a fresh scan no longer means no brief (the 07:15 job always writes the day's brief); the schedule's "already scanned"
  threshold is 4 hours, not 12 (an evening scan could skip the next morning); uncertain matches are listed once, then counted, not repeated daily.

## Accuracy
See `VALIDATION_MONITOR.md` (hand-labelled real announcements; what was caught, missed and misclassified, before and after, with the caveats).


## Update 25 Nov 2026: loan-ins
Short club names that could only mean one club ("Madison", "Birmingham", "Omaha") now count as that club, the club a loaned player comes from
is read from "on loan from X", and when two similar players exist only the one who matches both named clubs is linked. A position label that
differs between the announcement and the database no longer blocks a link when two named clubs agree (a goalkeeper versus an outfielder
always blocks). Details and results: `VALIDATION_MONITOR.md`, last section.
