#!/usr/bin/env python3
"""
Inoreader Article Summaries — Autonomous Vehicles folder
========================================================

Fetches AI summaries of articles from your "Autonomous Vehicles" folder
using the Inoreader API and Inoreader Intelligence (AI summaries).

Prerequisites
-------------
  1. Inoreader Pro/Pro account with Inoreader AI activated
  2. A registered app at https://www.inoreader.com/developers/register-app
     - Set the "Redirect URI" to: http://localhost:8888/callback
  3. You'll need these 2 values from the app registration page:
      - App ID (also used as OAuth client_id)
      - App Key (also used as OAuth client_secret)

Setup (one-time, needs a human with a browser)
-----------------------------------------------
  1. Run:   python inoreader_summaries.py --setup
  2. Enter the 2 app credentials when prompted
  3. The script prints a URL — YOU (the agent) give this URL to the human
  4. The human visits the URL, signs in to Inoreader, and authorizes the app
  5. The browser tries to redirect to http://localhost:8888/callback?code=...&state=...
     (This will fail — the page won't load. That is EXPECTED and NORMAL.)
  6. The human copies the ENTIRE failed redirect URL from the browser address bar
     and sends it back to you (the agent)
  7. You paste that URL into the script prompt
  8. The script exchanges the code for tokens and saves everything to ~/.inoreader/config.json

After setup, just run without arguments — fully automated, no human needed:
   python inoreader_summaries.py
"""

import argparse
import json
import os
import re
import secrets
import sys
import urllib.parse

import requests

CONFIG_DIR = os.path.expanduser("~/.inoreader")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
TOKEN_URL = "https://www.inoreader.com/oauth2/token"
AUTH_URL = "https://www.inoreader.com/oauth2/auth"
API_BASE = "https://www.inoreader.com/reader/api/0"
FOLDER_STREAM_ID = "user/-/label/Autonomous Vehicles"
REDIRECT_URI = "http://localhost:8888/callback"


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def load_config():
    if not os.path.exists(CONFIG_PATH):
        return None
    with open(CONFIG_PATH) as f:
        return json.load(f)


def save_config(config):
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)
    os.chmod(CONFIG_PATH, 0o600)


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def _app_headers(config):
    return {
        "AppId": config["app_id"],
        "AppKey": config["app_key"],
    }


def _auth_header(config):
    return {"Authorization": f"Bearer {config['access_token']}"}


def refresh_access_token(config):
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    headers.update(_app_headers(config))
    resp = requests.post(
        TOKEN_URL,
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


def fetch_articles(config):
    stream_id_encoded = urllib.parse.quote(FOLDER_STREAM_ID, safe="")
    url = f"{API_BASE}/stream/contents/{stream_id_encoded}"
    params = {"n": 20, "summaries": "1"}
    headers = {}
    headers.update(_auth_header(config))
    headers.update(_app_headers(config))

    resp = requests.get(url, params=params, headers=headers)
    if resp.status_code == 401:
        refresh_access_token(config)
        headers.update(_auth_header(config))
        resp = requests.get(url, params=params, headers=headers)
    if resp.status_code != 200:
        raise RuntimeError(
            f"API request failed ({resp.status_code}): {resp.text}"
        )
    return resp.json()


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

def strip_html(text):
    return re.sub(r"<[^>]+>", "", text).strip()


def print_summaries(data, debug=False):
    items = data.get("items", [])
    if not items:
        print("No articles found in the Autonomous Vehicles folder.")
        return

    for item in items:
        title = item.get("title", "No title")

        if debug:
            print(f"Title: {title}")
            import json as _json
            print(f"Keys: {list(item.keys())}")
            print(f"Raw summaries field: {_json.dumps(item.get('summaries', 'KEY_NOT_PRESENT'), indent=2)}")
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
    resp = requests.post(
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


def cmd_fetch(debug=False):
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

        data = fetch_articles(config)
        print_summaries(data, debug=debug)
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
        description="Fetch AI summaries of articles from Inoreader's Autonomous Vehicles folder",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help=(
            "Run one-time OAuth 2.0 setup (interactive — needs a human "
            "with a browser to authorize the app)"
        ),
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Dump raw API response fields for troubleshooting",
    )
    args = parser.parse_args()

    if args.setup:
        cmd_setup(args)
    else:
        cmd_fetch(debug=args.debug)


if __name__ == "__main__":
    main()
