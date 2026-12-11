# league-to-playlists

Turn a [Music League](https://app.musicleague.com) league into Spotify playlists: one private playlist per member, containing their submissions in round order.

## How it works

1. `musicleague_scrape.py` opens a browser, logs in to Music League, and saves every round's submissions to `musicleague_data.json`.
2. `spotify_playlists.py` reads that file and creates or updates one playlist per member.
3. `run_all.py` runs both in order.

## Setup

```
pip install -r requirements.txt
playwright install chromium
```

Create a Spotify app at <https://developer.spotify.com/dashboard>:

- Set the redirect URI to `http://127.0.0.1:8888/callback`
- Note the **Client ID** and **Client Secret**

## Usage

```
python run_all.py
```

You'll be asked for:

1. **The league URL**, e.g. `https://app.musicleague.com/l/<id>/`
2. **Your Spotify Client ID and Secret**

The first run opens a browser. Log in to Music League with Spotify, then press Enter in the terminal. Both logins are saved locally, so later runs skip this.

Options:

```
python run_all.py --skip-scrape      # reuse existing scraped data
python run_all.py --skip-playlists   # scrape only
```

## Test mode

By default, only one member's playlist is built. Edit the top of `spotify_playlists.py`:

```python
TEST_MODE = True            # False = build for everyone
TEST_MEMBER = "Liam Macpherson"
```

Re-running is safe. Playlists are remembered in `playlist_state.json` and updated, not duplicated.

## Notes

- Playlists are private and named with the `PLAYLIST_PREFIX` set in `spotify_playlists.py`.
- Spotify's API can't create playlist folders. Drag the playlists into a folder yourself.
- Spotify requires the app owner to have Premium, and limits new apps to 5 authorized users.
- Rounds still being voted on have no results yet, so they're skipped.
- The scraper reads Music League's page layout, so it may need updating if the site changes.
- Keep `ml_profile/` and `.spotify_cache` private. They hold your saved logins and are git-ignored.
