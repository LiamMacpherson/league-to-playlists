#!/usr/bin/env python3
"""
Build one Spotify playlist per Music League member, containing that member's
submissions in round order. Consumes musicleague_data.json from
musicleague_scrape.py.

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
import os
import re
import sys
import time
import warnings
from getpass import getpass
from pathlib import Path

import requests
from spotipy.oauth2 import SpotifyOAuth

# ---------------------------------------------------------------------------
# TEST TOGGLE
#   True  -> only build the playlist for TEST_MEMBER
#   False -> build playlists for every member
TEST_MODE = True
TEST_MEMBER = "Liam Macpherson"
# ---------------------------------------------------------------------------

DATA_FILE = "musicleague_data.json"
STATE_FILE = "playlist_state.json"
PUBLIC = False  # playlists are created private
API = "https://api.spotify.com/v1"

REDIRECT_URI = "http://127.0.0.1:8888/callback"
auth = None  # created in main() once credentials are entered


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


def track_uri(song):
    m = re.search(r"/track/([A-Za-z0-9]+)", song.get("link", ""))
    return f"spotify:track:{m.group(1)}" if m else None


def get_league_name():
    return json.loads(Path(DATA_FILE).read_text(encoding="utf-8")).get("league_name")


def load_member_tracks():
    """-> {member: [(round, round_title, uri, 'Song - Artist'), ...]} in round order."""
    rounds = json.loads(Path(DATA_FILE).read_text(encoding="utf-8")).get("rounds")
    out = {}
    for r in sorted(rounds, key=lambda r: r["round"]):
        for s in r["songs"]:
            uri = track_uri(s)
            if s.get("submitter") and uri:
                out.setdefault(s["submitter"], []).append(
                    (r["round"], r["title"], uri, f'{s["title"]} - {s["artist"]}'))
    return out


def get_or_create_playlist(state, league_name, member, description):
    name = league_name + " - "+ member
    pid = state.get(member)
    if pid:
        # Update the description; if the playlist was deleted this errors -> recreate.
        r = requests.put(f"{API}/playlists/{pid}", headers=headers(), timeout=30,
                         json={"name": name, "description": description})
        if r.ok:
            return pid
    pl = call("POST", "/me/playlists",
              json={"name": name, "description": description, "public": PUBLIC})
    state[member] = pl["id"]
    return pl["id"]


def set_items(pid, uris):
    """Replace playlist contents (first 100), then append the rest."""
    call("PUT", f"/playlists/{pid}/items", json={"uris": uris[:100]})
    for i in range(100, len(uris), 100):
        call("POST", f"/playlists/{pid}/items", json={"uris": uris[i:i + 100]})


def main():
    prompt_for_credentials()
    league_name = get_league_name()
    members = load_member_tracks()
    if TEST_MODE:
        if TEST_MEMBER not in members:
            sys.exit(f"TEST_MEMBER {TEST_MEMBER!r} not found. Members: {sorted(members)}")
        members = {TEST_MEMBER: members[TEST_MEMBER]}
        print(f"TEST MODE: building only for {TEST_MEMBER}")
    else:
        print(f"Building playlists for {len(members)} members")

    state_path = Path(STATE_FILE)
    state = json.loads(state_path.read_text()) if state_path.exists() else {}

    for member, tracks in sorted(members.items(), key=lambda kv: kv[0].lower()):
        desc = f"{member}'s Music League submissions, one per round, in round order."
        pid = get_or_create_playlist(state, league_name, member, desc)
        set_items(pid, [t[2] for t in tracks])
        state_path.write_text(json.dumps(state, indent=2))  # save as we go
        print(f"\n{member}: {len(tracks)} tracks -> https://open.spotify.com/playlist/{pid}")
        for rnd, title, _, label in tracks:
            print(f"  R{rnd} ({title}): {label}")


if __name__ == "__main__":
    main()
