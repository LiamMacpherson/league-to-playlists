#!/usr/bin/env python3
"""
Build Spotify playlists from a scraped Music League league
(musicleague_data.json, produced by musicleague_scrape.py):

  * "<league> - <member>"          one per member, their submissions in round order
  * "<league> - best of the best"  the MOST UPVOTED song from every round
  * "<league> - worst of the worst" the MOST DOWNVOTED song from every round

"Most upvoted" / "most downvoted" are judged on the votes a song received,
not on its final rank, so they aren't necessarily the 1st / last place songs.

Setup:
    pip install spotipy requests
    Create an app at https://developer.spotify.com/dashboard with the redirect
    URI  http://127.0.0.1:8888/callback  (the app owner needs Spotify Premium).
    The script will ask for the app's Client ID and Client Secret.

Run:
    python spotify_playlists.py

Safe to re-run: playlist IDs are remembered in playlist_state.json and their
contents are replaced, so you won't get duplicate playlists.
"""
import json
import re
import sys
import time
import warnings
from getpass import getpass
from pathlib import Path

import requests
from spotipy.oauth2 import SpotifyOAuth

# ---------------------------------------------------------------------------
# TOGGLES
#   TEST_MODE  True  -> per-member playlists only for TEST_MEMBER
#              False -> per-member playlists for everyone
#   BUILD_LEAGUE_PLAYLISTS  also build "best of the best" / "worst of the worst"
TEST_MODE = True
TEST_MEMBER = "Liam Macpherson"
BUILD_LEAGUE_PLAYLISTS = True
# ---------------------------------------------------------------------------

DATA_FILE = "musicleague_data.json"
STATE_FILE = "playlist_state.json"
PUBLIC = False  # playlists are created private
API = "https://api.spotify.com/v1"

REDIRECT_URI = "http://127.0.0.1:8888/callback"
auth = None  # created in main() once credentials are entered


# --- Spotify auth / API ----------------------------------------------------

def prompt_for_credentials():
    global auth
    print("Before continuing, make sure you've created an app at https://developer.spotify.com/dashboard")
    print(f"with the redirect URI:  {REDIRECT_URI}\n")
    client_id = input("Spotify CLIENT_ID: ").strip()
    client_secret = getpass("Spotify CLIENT_SECRET (hidden): ").strip()
    if not client_id or not client_secret:
        sys.exit("Client ID and secret are required.")
    auth = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=REDIRECT_URI,
        scope="playlist-modify-private playlist-modify-public",
        cache_path=".spotify_cache",
        open_browser=True,
    )


def headers():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        token = auth.get_access_token(as_dict=False)  # refreshes when expired
    return {"Authorization": f"Bearer {token}"}


def call(method, path, **kw):
    """requests wrapper with 429 backoff and readable errors."""
    for _ in range(5):
        r = requests.request(method, API + path, headers=headers(), timeout=30, **kw)
        if r.status_code == 429:
            time.sleep(int(r.headers.get("Retry-After", "2")) + 1)
            continue
        if not r.ok:
            sys.exit(f"Spotify {method} {path} -> {r.status_code}: {r.text}")
        return r.json() if r.text else {}
    sys.exit(f"Spotify {method} {path}: too many rate-limit retries")


def set_items(pid, uris):
    """Replace playlist contents (first 100), then append the rest."""
    call("PUT", f"/playlists/{pid}/items", json={"uris": uris[:100]})
    for i in range(100, len(uris), 100):
        call("POST", f"/playlists/{pid}/items", json={"uris": uris[i:i + 100]})


def upsert_playlist(state, key, name, description, uris):
    """Create the playlist (or update the remembered one) and replace its tracks."""
    pid = state.get(key)
    if pid:
        # If the playlist was deleted in Spotify this fails -> recreate below.
        r = requests.put(f"{API}/playlists/{pid}", headers=headers(), timeout=30,
                         json={"name": name, "description": description})
        if not r.ok:
            pid = None
    if not pid:
        pid = call("POST", "/me/playlists",
                   json={"name": name, "description": description, "public": PUBLIC})["id"]
        state[key] = pid
    set_items(pid, uris)
    save_state(state)
    return pid


# --- state / data ----------------------------------------------------------

def load_state():
    p = Path(STATE_FILE)
    return json.loads(p.read_text()) if p.exists() else {}


def save_state(state):
    Path(STATE_FILE).write_text(json.dumps(state, indent=2))  # saved as we go


def load_data():
    data = json.loads(Path(DATA_FILE).read_text(encoding="utf-8"))
    league_name = data.get("league_name") or "Music League"
    rounds = sorted(data["rounds"], key=lambda r: r["round"])
    return league_name, rounds


def track_uri(song):
    m = re.search(r"/track/([A-Za-z0-9]+)", song.get("link", ""))
    return f"spotify:track:{m.group(1)}" if m else None


def num(song, field):
    try:
        return int(song.get(field) or 0)
    except (TypeError, ValueError):
        return 0


def label(song):
    return f'{song["title"]} - {song["artist"]}'


# --- selecting tracks ------------------------------------------------------

def member_tracks(rounds):
    """-> {member: [(round, round_title, uri, 'Song - Artist'), ...]} in round order."""
    out = {}
    for r in rounds:
        for s in r["songs"]:
            uri = track_uri(s)
            if s.get("submitter") and uri:
                out.setdefault(s["submitter"], []).append((r["round"], r["title"], uri, label(s)))
    return out


def pick_extremes(rounds):
    """
    For each round pick the song with the most upvotes and the one with the most
    downvotes. Ties are broken by total points (higher wins for upvotes, lower
    for downvotes). Rounds with no upvotes / downvotes are skipped.

    -> (best, worst), each a list of (round, title, uri, label, vote_count)
    """
    best, worst = [], []
    for r in rounds:
        songs = [s for s in r["songs"] if track_uri(s) and "upvotes" in s]
        if not songs:
            continue  # unfinished round, or data scraped before votes were captured
        top = max(songs, key=lambda s: (num(s, "upvotes"), num(s, "points")))
        if num(top, "upvotes") > 0:
            best.append((r["round"], r["title"], track_uri(top), label(top), num(top, "upvotes")))
        low = max(songs, key=lambda s: (num(s, "downvotes"), -num(s, "points")))
        if num(low, "downvotes") > 0:
            worst.append((r["round"], r["title"], track_uri(low), label(low), num(low, "downvotes")))
    return best, worst


# --- building playlists ----------------------------------------------------

def build_member_playlists(state, league_name, rounds):
    members = member_tracks(rounds)
    if TEST_MODE:
        if TEST_MEMBER not in members:
            sys.exit(f"TEST_MEMBER {TEST_MEMBER!r} not found. Members: {sorted(members)}")
        members = {TEST_MEMBER: members[TEST_MEMBER]}
        print(f"TEST MODE: building member playlists only for {TEST_MEMBER}")
    else:
        print(f"Building playlists for {len(members)} members")

    for member, tracks in sorted(members.items(), key=lambda kv: kv[0].lower()):
        desc = f"{member}'s Music League submissions, one per round, in round order."
        pid = upsert_playlist(state, member, f"{league_name} - {member}", desc,
                              [t[2] for t in tracks])
        print(f"\n{member}: {len(tracks)} tracks -> https://open.spotify.com/playlist/{pid}")
        for rnd, title, _, lbl in tracks:
            print(f"  R{rnd} ({title}): {lbl}")


def build_league_playlists(state, league_name, rounds):
    best, worst = pick_extremes(rounds)
    if not best and not worst:
        print("\nNo vote data found. Re-run musicleague_scrape.py to capture upvotes/downvotes.")
        return

    specs = [
        ("best of the best", "up", best,
         "The most upvoted song from each round (not necessarily the winner)."),
        ("worst of the worst", "down", worst,
         "The most downvoted song from each round (not necessarily last place)."),
    ]
    for suffix, word, picks, desc in specs:
        if not picks:
            print(f"\n{suffix}: nothing to add")
            continue
        # league-namespaced key so playlists from different leagues don't collide
        pid = upsert_playlist(state, f"{league_name}::{suffix}", f"{league_name} - {suffix}",
                              desc, [p[2] for p in picks])
        print(f"\n{suffix}: {len(picks)} tracks -> https://open.spotify.com/playlist/{pid}")
        for rnd, title, _, lbl, n in picks:
            print(f"  R{rnd} ({title}): {lbl}  [{n} {word}votes]")


def main():
    prompt_for_credentials()
    league_name, rounds = load_data()
    state = load_state()

    build_member_playlists(state, league_name, rounds)
    if BUILD_LEAGUE_PLAYLISTS:
        build_league_playlists(state, league_name, rounds)


if __name__ == "__main__":
    main()