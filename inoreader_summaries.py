#!/usr/bin/env python3
"""
Inoreader Article Summaries
============================

Fetches AI summaries of articles from your Inoreader account using
Inoreader Intelligence (AI summaries).

By default fetches unread articles from your entire account, displays
summaries, and marks them as read. Can be scoped to a specific folder.

Prerequisites
--------------
  1. Inoreader Pro/Pro account with Inoreader AI activated
  2. A registered app at https://www.inoreader.com/developers/register-app
     - Set the "Redirect URI" to: http://localhost:8888/callback
  3. You'll need these 2 values from the app registration page:
     - App ID (also used as OAuth client_id)
     - App Key (also used as OAuth client_secret)

Setup (one-time, needs a human with a browser)
-----------------------------------------------
  1. Run:           python inoreader_summaries.py --setup
  2. Enter the 2 app credentials when prompted
  3. The script prints a URL — YOU (the agent) give this URL to the human
  4. The human visits the URL, signs in to Inoreader, and authorizes the app
  5. The browser tries to redirect to http://localhost:8888/callback?code=...&state=...
     (This will fail — the page won't load. That is EXPECTED and NORMAL.)
  6. The human copies the ENTIRE failed redirect URL from the browser address bar
     and sends it back to you (the agent)
  7. You paste that URL into the script prompt
  8. The script exchanges the code for tokens and saves everything to ~/.inoreader/config.json

Usage
------
  python inoreader_summaries.py                          # 20 newest unread, mark as read
  python inoreader_summaries.py -n 50 -d 7               # 50 unread from last 7 days
  python inoreader_summaries.py --no-mark-read            # don't mark as read
  python inoreader_summaries.py --folder "Autonomous Vehicles"  # specific folder
  python inoreader_summaries.py -n 10 -d 3 --folder "AI"       # combined
"""

import argparse
import html
import json
import os
import re
import secrets
import sys
import time
import urllib.parse

import requests

CONFIG_DIR = os.path.expanduser("~/.inoreader")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
TOKEN_URL = "https://www.inoreader.com/oauth2/token"
AUTH_URL = "https://www.inoreader.com/oauth2/auth"
API_BASE = "https://www.inoreader.com/reader/api/0"
READING_LIST_ID = "user/-/state/com.google/reading-list"
REDIRECT_URI = "http://localhost:8888/callback"
REQUEST_TIMEOUT = 30

# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def load_config():
    if not os.path.exists(CONFIG_PATH):
        return None
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except json.JSONDecodeError:
        print(
            f"Error: {CONFIG_PATH} is corrupted. Delete it and run --setup again.",
            file=sys.stderr,
        )
        sys.exit(1)


def save_config(config):
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)
    os.chmod(CONFIG_PATH, 0o600)


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------

def _app_headers(config):
    return {
        "AppId": config["app_id"],
        "AppKey": config["app_key"],
    }


def _auth_header(config):
    return {"Authorization": f"Bearer {config['access_token']}"}


def _request(method, url, config=None, **kwargs):
    kwargs.setdefault("timeout", REQUEST_TIMEOUT)
    return requests.request(method, url, **kwargs)


# ---------------------------------------------------------------------------
# Token management
# ---------------------------------------------------------------------------

def refresh_access_token(config):
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    headers.update(_app_headers(config))
    resp = _request(
        "POST",
        TOKEN_URL,
        config=config,
        data={
            "client_id": config["app_id"],
            "client_secret": config["app_key"],
            "grant_type": "refresh_token",
            "refresh_token": config["refresh_token"],
        },
        headers=headers,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Token refresh failed ({resp.status_code}): {resp.text}"
        )
    data = resp.json()
    config["access_token"] = data["access_token"]
    if "refresh_token" in data:
        config["refresh_token"] = data["refresh_token"]
    save_config(config)
    return config["access_token"]


# ---------------------------------------------------------------------------
# API calls
# ---------------------------------------------------------------------------

def fetch_folders(config):
    headers = {}
    headers.update(_auth_header(config))
    headers.update(_app_headers(config))
    resp = _request(
        "GET",
        f"{API_BASE}/tag/list",
        params={"types": "1"},
        headers=headers,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Failed to fetch folder list ({resp.status_code}): {resp.text}"
        )
    data = resp.json()
    folders = []
    for tag in data.get("tags", []):
        tid = tag.get("id", "")
        if "/label/" not in tid:
            continue
        name = tid.split("/label/", 1)[1]
        folders.append({"id": tid, "name": name, "stream_id": f"user/-/label/{name}"})
    return folders


def fetch_articles(config, stream_id, count=20, days=None):
    stream_id_encoded = urllib.parse.quote(stream_id, safe="")
    url = f"{API_BASE}/stream/contents/{stream_id_encoded}"
    params = {
        "n": max(1, min(count, 100)),
        "summaries": "1",
        "xt": "user/-/state/com.google/read",
    }
    if days is not None and days > 0:
        params["ot"] = int(time.time()) - (days * 86400)

    headers = {}
    headers.update(_auth_header(config))
    headers.update(_app_headers(config))

    resp = _request("GET", url, params=params, headers=headers)
    if resp.status_code == 401:
        refresh_access_token(config)
        headers.update(_auth_header(config))
        resp = _request("GET", url, params=params, headers=headers)
    if resp.status_code != 200:
        raise RuntimeError(
            f"API request failed ({resp.status_code}): {resp.text}"
        )
    return resp.json()


def mark_as_read(config, item_ids):
    if not item_ids:
        return
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    headers.update(_app_headers(config))
    headers.update(_auth_header(config))
    data = {"a": "user/-/state/com.google/read", "i": item_ids}
    resp = _request("POST", f"{API_BASE}/edit-tag", data=data, headers=headers)
    if resp.status_code != 200:
        raise RuntimeError(
            f"Failed to mark articles as read ({resp.status_code}): {resp.text}"
        )


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

def strip_html(text):
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return text.strip()


def print_summaries(data, debug=False, source_name="reading-list"):
    items = data.get("items", [])
    if not items:
        print(f"No unread articles found in {source_name}.")
        return

    for item in items:
        title = item.get("title", "No title")

        if debug:
            print(f"Title: {title}")
            print(f"  Id: {item.get('id', 'N/A')}")
            print(f"  Keys: {list(item.keys())}")
            summaries_raw = item.get("summaries", "KEY_NOT_PRESENT")
            print(f"  Raw summaries: {json.dumps(summaries_raw, indent=4)}")
            print("---")
            continue

        canonical = item.get("canonical", [])
        url = canonical[0].get("href", "") if canonical else ""
        summaries = item.get("summaries", [])
        summary_text = ""
        if summaries:
            raw = summaries[0].get("summary", "")
            summary_text = strip_html(raw)

        print(f"Title: {title}")
        if url:
            print(f"URL:   {url}")
        if summary_text:
            print(f"Summary: {summary_text}")
        print("---")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_setup(args):
    config = {}

    print("Enter your Inoreader app credentials")
    print("(from https://www.inoreader.com/developers/register-app)")
    print()
    config["app_id"] = input("App ID: ").strip()
    config["app_key"] = input("App Key: ").strip()

    state = secrets.token_urlsafe(32)
    auth_url = (
        f"{AUTH_URL}"
        f"?client_id={urllib.parse.quote(config['app_id'])}"
        f"&redirect_uri={urllib.parse.quote(REDIRECT_URI)}"
        f"&response_type=code&scope=read"
        f"&state={urllib.parse.quote(state)}"
    )

    print()
    print("=" * 70)
    print("STEP 1 — Give this URL to the human:")
    print("=" * 70)
    print(auth_url)
    print()
    print("=" * 70)
    print("STEP 2 — Tell the human to:")
    print("  1. Open the URL above in their browser")
    print("  2. Sign in to Inoreader and authorize the app")
    print("  3. The browser will try to redirect to a page that")
    print("     doesn't load (that is EXPECTED)")
    print("  4. Copy the ENTIRE failed redirect URL from the")
    print("     browser address bar and send it back")
    print("=" * 70)
    print()
    print("Paste the redirect URL here and press Enter:")

    redirect_received = input().strip()
    parsed = urllib.parse.urlparse(redirect_received)
    query_params = urllib.parse.parse_qs(parsed.query)

    code = query_params.get("code", [None])[0]
    returned_state = query_params.get("state", [None])[0]

    if not code:
        print(
            "Error: No 'code' parameter found in the redirect URL.\n"
            "Make sure you copy the full URL from the address bar.",
            file=sys.stderr,
        )
        sys.exit(1)

    if returned_state != state:
        print(
            "Error: State parameter mismatch. The request may have been tampered with.\n"
            "Please run --setup again.",
            file=sys.stderr,
        )
        sys.exit(1)

    print("Exchanging authorization code for tokens...")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    headers.update(_app_headers(config))
    resp = _request(
        "POST",
        TOKEN_URL,
        data={
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": config["app_id"],
            "client_secret": config["app_key"],
            "scope": "read",
            "grant_type": "authorization_code",
        },
        headers=headers,
    )
    if resp.status_code != 200:
        print(
            f"Error: Token exchange failed ({resp.status_code}):\n{resp.text}",
            file=sys.stderr,
        )
        sys.exit(1)

    token_data = resp.json()
    config["access_token"] = token_data["access_token"]
    config["refresh_token"] = token_data["refresh_token"]

    save_config(config)
    print(f"Credentials and tokens saved to {CONFIG_PATH}")
    print("Setup complete! Run the script without arguments to fetch summaries.")


def cmd_fetch(debug=False, count=20, days=None, folder=None, no_mark_read=False):
    config = load_config()
    if not config:
        print(
            "No configuration found.\n"
            f"Run with --setup first to create {CONFIG_PATH}.",
            file=sys.stderr,
        )
        sys.exit(1)

    required = {"app_id", "app_key", "refresh_token"}
    missing = required - set(config.keys())
    if missing:
        print(
            f"Configuration is incomplete. Missing keys: {', '.join(sorted(missing))}\n"
            "Run --setup again.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        if "access_token" not in config:
            refresh_access_token(config)

        if folder:
            folders = fetch_folders(config)
            match = None
            for f in folders:
                if f["name"].lower() == folder.lower():
                    match = f
                    break
            if not match:
                print(
                    f"Folder '{folder}' not found.\n"
                    "Available folders:",
                    file=sys.stderr,
                )
                for i, f in enumerate(folders, 1):
                    print(f"  {i}. {f['name']}", file=sys.stderr)
                sys.exit(1)
            stream_id = match["stream_id"]
            source_name = folder
        else:
            stream_id = READING_LIST_ID
            source_name = "reading-list"

        data = fetch_articles(config, stream_id, count=count, days=days)
        print_summaries(data, debug=debug, source_name=source_name)

        if not debug and not no_mark_read:
            item_ids = [item["id"] for item in data.get("items", []) if "id" in item]
            if item_ids:
                mark_as_read(config, item_ids)

    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except requests.exceptions.RequestException as e:
        print(f"Network error: {e}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Fetch AI summaries of articles from your Inoreader account",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Run one-time OAuth 2.0 setup (interactive)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Dump raw API response for troubleshooting",
    )
    parser.add_argument(
        "-n", "--count",
        type=int,
        default=20,
        help="Number of articles to fetch (max 100, default 20)",
    )
    parser.add_argument(
        "-d", "--days",
        type=int,
        default=None,
        help="Only articles from the last N days",
    )
    parser.add_argument(
        "--folder",
        type=str,
        default=None,
        help="Only fetch from a specific folder/tag (by name)",
    )
    parser.add_argument(
        "--no-mark-read",
        action="store_true",
        help="Don't mark fetched articles as read",
    )
    args = parser.parse_args()

    if args.setup:
        cmd_setup(args)
    else:
        if args.count < 1:
            parser.error("--count must be at least 1")
        cmd_fetch(
            debug=args.debug,
            count=args.count,
            days=args.days,
            folder=args.folder,
            no_mark_read=args.no_mark_read,
        )


if __name__ == "__main__":
    main()
