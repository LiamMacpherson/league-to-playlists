#!/usr/bin/env python3
"""
Scrape a Music League league into a per-member list of submissions.

Setup:
    pip install playwright
    playwright install chromium

Run:
    python musicleague_scrape.py   (you'll be asked for the league URL)

First run opens a browser: log in with Spotify, then press Enter in the terminal.
The login is saved in ./ml_profile so later runs skip it.
"""
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

LEAGUE_ID = None   # set at runtime from the URL you enter
LEAGUE_URL = None
PROFILE_DIR = "ml_profile"
DEBUG_DIR = Path("debug")
OUTPUT_FILE = "musicleague_by_member.txt"
CSV_FILE = "musicleague_matrix.csv"  # members x rounds, points per round
CUMULATIVE_CSV_FILE = "musicleague_cumulative.csv"  # same layout, running total after each round
JSON_FILE = "musicleague_data.json"  # consumed by spotify_playlists.py

ROUND_LINK_RE = None  # built once the league ID is known

# Results are injected by htmx after load; each song is one of these cards.
SONG_CARD = 'div.card[id^="spotify:track:"]'

# Runs in the browser: pulls every song card on a results page.
EXTRACT_JS = """
els => els.map(c => {
  const ps = c.querySelectorAll('p.card-text');
  const t = e => e ? e.innerText.replace(/\\s+/g, ' ').trim() : '';
  // individual votes given to this song (the numbers in the voter rows)
  const votes = [...c.querySelectorAll('.card-footer .col-auto > h6.m-0')]
    .map(h => parseInt(h.innerText.replace('\u2212', '-'), 10))
    .filter(n => !isNaN(n));
  const ptsNums = t(c.querySelector('.col-auto.text-end h3')).match(/-?\\d+/g) || [];
  return {
    title: t(c.querySelector('h6.card-title a')),
    artist: t(ps[0]),
    album: t(ps[1]),
    submitter: t(c.querySelector('[class*="rank-"] h6.fw-semibold')),
    link: (c.querySelector('h6.card-title a') || {}).href || '',
    // A struck-through score is replaced by a second number; the LAST number is the real score.
    points: ptsNums.length ? ptsNums[ptsNums.length - 1] : '',
    original_points: ptsNums.length > 1 ? ptsNums[0] : '',  // the struck-through score, if any
    upvotes: votes.filter(n => n > 0).reduce((a, b) => a + b, 0),
    downvotes: votes.filter(n => n < 0).reduce((a, b) => a - b, 0),
  };
})
"""


def to_int(value):
    """Points arrive as text ('17', '-2', ''); blank/unparseable counts as 0."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def prompt_for_league():
    """Ask for the league URL and set LEAGUE_ID / LEAGUE_URL / ROUND_LINK_RE."""
    global LEAGUE_ID, LEAGUE_URL, ROUND_LINK_RE
    while True:
        url = input("Music League URL (e.g. https://app.musicleague.com/l/<id>/): ").strip()
        m = re.search(r"/l/([0-9a-f]{32})", url)
        if m:
            break
        print("Couldn't find a league ID in that URL. It should contain /l/ followed by 32 characters.")
    LEAGUE_ID = m.group(1)
    LEAGUE_URL = f"https://app.musicleague.com/l/{LEAGUE_ID}/"
    ROUND_LINK_RE = re.compile(rf"/l/{LEAGUE_ID}/([0-9a-f]{{32}})/?$")


def ensure_logged_in(page):
    page.goto(LEAGUE_URL, wait_until="domcontentloaded")
    try:
        page.wait_for_selector(f'a[href*="/l/{LEAGUE_ID}/"]', timeout=8000)
        logged_in = "login" not in page.url.lower()
    except PWTimeout:
        logged_in = False
    if not logged_in:
        print("Log in with Spotify in the browser window, make sure the league page loads,")
        input("then press Enter here... ")
        page.goto(LEAGUE_URL, wait_until="domcontentloaded")


def get_round_urls(page):
    # Round list is also loaded via htmx; give it a moment.
    try:
        page.wait_for_function(
            """re => [...document.querySelectorAll('a')].some(a => new RegExp(re).test(a.pathname))""",
            arg=ROUND_LINK_RE.pattern, timeout=15000)
    except PWTimeout:
        pass
    hrefs = page.eval_on_selector_all("a", "els => els.map(e => e.href)")
    seen, urls = set(), []
    for h in hrefs:
        path = re.sub(r"^https?://[^/?#]+", "", h or "").split("?")[0]
        if ROUND_LINK_RE.search(path) and h not in seen:
            seen.add(h)
            urls.append(h)
    return urls


def scrape_round(page, url, idx):
    page.goto(url, wait_until="domcontentloaded")
    try:
        page.wait_for_selector(SONG_CARD, timeout=15000)
    except PWTimeout:
        pass  # round not finished / no results yet
    DEBUG_DIR.mkdir(exist_ok=True)
    (DEBUG_DIR / f"round_{idx}.html").write_text(page.content(), encoding="utf-8")

    label_el = page.locator("span.card-text.text-body-tertiary").first
    label = label_el.inner_text().strip() if label_el.count() else ""
    m = re.search(r"(\d+)", label)
    number = int(m.group(1)) if m else None
    title_el = page.locator("h5.card-title").first
    title = title_el.inner_text().strip() if title_el.count() else ""

    songs = page.eval_on_selector_all(SONG_CARD, EXTRACT_JS)
    return number, title, songs


def main():
    prompt_for_league()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(PROFILE_DIR, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        ensure_logged_in(page)
        round_urls = get_round_urls(page)
        if not round_urls:
            sys.exit("No round links found.")
        league_name = page.locator("h4.card-title.text-wrap a").first.text_content().strip()
        print(f"Found {len(round_urls)} rounds for league named \"{league_name}\"")
        rounds = []  # (page_number, title, songs) in league-page order
        for i, url in enumerate(round_urls, 1):
            number, title, songs = scrape_round(page, url, i)
            print(f"  [{i}] page says round {number}: {title!r} -> {len(songs)} submissions")
            rounds.append((number, title, songs))
        ctx.close()

    # Order rounds chronologically. Trust the page's own round numbers if they're
    # all present and unique; otherwise assume the league page lists newest first.
    nums = [r[0] for r in rounds]
    if None not in nums and len(set(nums)) == len(nums):
        rounds.sort(key=lambda r: r[0])
    else:
        rounds.reverse()
    # Use position as the round id so nothing can collide.
    rounds = [(i, t, sg) for i, (_, t, sg) in enumerate(rounds, 1)]

    by_member = defaultdict(dict)  # member -> {round_position: "Song - Artist"}
    by_points = defaultdict(dict)  # member -> {round_position: points}
    for pos, _, songs in rounds:
        for sg in songs:
            if sg["submitter"]:
                by_member[sg["submitter"]][pos] = f'{sg["title"]} - {sg["artist"]}'
                by_points[sg["submitter"]][pos] = sg["points"]

    Path(JSON_FILE).write_text(json.dumps(
        {"league_name": league_name, "rounds":[{"round": pos, "title": t, "songs": sg} for pos, t, sg in rounds]},
        ensure_ascii=False, indent=2), encoding="utf-8")

    # CSV: one row per member, one column per round (points received, blank = no submission)
    with open(CSV_FILE, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Member"] + [f"R{pos}: {title}" for pos, title, _ in rounds])
        for member in sorted(by_member, key=str.lower):
            w.writerow([member] + [by_points[member].get(pos, "") for pos, _, _ in rounds])

    # CSV 2: same layout, but each cell is the member's running total after that round
    # (rounds they skipped add 0, so their total carries forward)
    with open(CUMULATIVE_CSV_FILE, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Member"] + [f"R{pos}: {title}" for pos, title, _ in rounds])
        for member in sorted(by_member, key=str.lower):
            running, row = 0, []
            for pos, _, _ in rounds:
                running += to_int(by_points[member].get(pos, ""))
                row.append(running)
            w.writerow([member] + row)

    lines = []
    for member in sorted(by_member, key=str.lower):
        lines.append(member)
        for number, title, _ in rounds:
            lines.append(f"  Round {number} ({title}): {by_member[member].get(number, '-')}")
        lines.append("")

    out = "\n".join(lines)
    Path(OUTPUT_FILE).write_text(out, encoding="utf-8")
    print("\n" + out)
    print(f"Saved to {OUTPUT_FILE}, {CSV_FILE} and {CUMULATIVE_CSV_FILE}")


if __name__ == "__main__":
    main()