#!/usr/bin/env python3
"""
Run the Music League scraper, then the Spotify playlist builder.

    python run_all.py                  # both steps
    python run_all.py --skip-scrape    # reuse existing musicleague_data.json
    python run_all.py --skip-playlists # scrape only

Each script prompts for its own input (league URL, Spotify client ID/secret),
so this just runs them in order in the same terminal.
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRAPER = HERE / "musicleague_scrape.py"
PLAYLISTS = HERE / "spotify_playlists.py"


def run(script):
    print(f"\n=== Running {script.name} ===\n", flush=True)
    # Same interpreter, same cwd, inherited stdin/stdout so prompts work.
    result = subprocess.run([sys.executable, str(script)], cwd=HERE)
    if result.returncode != 0:
        sys.exit(f"\n{script.name} failed (exit code {result.returncode}). Stopping.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-scrape", action="store_true", help="skip the Music League scrape")
    ap.add_argument("--skip-playlists", action="store_true", help="skip the Spotify playlist step")
    args = ap.parse_args()

    if not args.skip_scrape:
        run(SCRAPER)
    if not args.skip_playlists:
        run(PLAYLISTS)
    print("\nDone.")


if __name__ == "__main__":
    main()
