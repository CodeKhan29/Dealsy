"""Copies new posts from your Telegram channel to your WhatsApp channel through Whapi.Cloud.
NOTE: Whapi links your WhatsApp number like WhatsApp Web. It is not an official Meta API, so use a
separate number as the channel admin and keep the pace slow (see the settings below)."""
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import copy_deals as base   # reuses the Telegram channel reader and the age check

# ---- Settings you can change -------------------------------------------------
MAX_PER_RUN = 2           # messages per run
MAX_PER_DAY = 40          # messages per day
MAX_AGE_MINUTES = 120     # skip posts older than this
PAUSE_SECONDS = (15, 40)  # random wait between two messages in one run
# ------------------------------------------------------------------------------

API = "https://gate.whapi.cloud"
SOURCE = os.environ.get("TELEGRAM_CHANNEL", "").lstrip("@")
TOKEN = os.environ.get("WHAPI_TOKEN", "")
CHANNEL = os.environ.get("WHATSAPP_CHANNEL_ID", "").strip()      # like 120363171744447809@newsletter
DRY_RUN = os.environ.get("WHATSAPP_DRY_RUN") == "1"
STATE_FILE = Path("whatsapp_state.json")
IST = timezone(timedelta(hours=5, minutes=30))
base.MAX_AGE_MINUTES = MAX_AGE_MINUTES


def call(method, path, payload=None):
    request = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/json",
                 "Content-Type": "application/json", "User-Agent": "deals-bot/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def clean(text):
    lines = [line.rstrip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def list_channels():
    """Prints your WhatsApp channels so you can copy the ID."""
    print("Your WhatsApp channels (copy the id ending in @newsletter):")
    print(json.dumps(call("GET", "/newsletters"), ensure_ascii=False)[:2000])


def main():
    if not TOKEN or not SOURCE:
        raise SystemExit("Set the WHAPI_TOKEN and TELEGRAM_CHANNEL secrets.")
    if not CHANNEL:
        list_channels()
        raise SystemExit("WHATSAPP_CHANNEL_ID is not set. Add it as a secret using an id from above.")
    posts = base.fetch_posts(SOURCE)
    if not posts:
        raise SystemExit("No posts found. Is your Telegram channel public?")
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    if "last" not in state:
        state["last"] = posts[-1]["id"]
        STATE_FILE.write_text(json.dumps(state))
        print("First run: will copy posts made from now on.")
        return
    today = datetime.now(IST).date().isoformat()
    if state.get("day") != today:
        state["day"], state["count"] = today, 0
    sent = 0
    for post in (p for p in posts if p["id"] > state["last"]):
        if sent >= MAX_PER_RUN or state["count"] >= MAX_PER_DAY:
            break
        text = clean(post["text"])
        if base.too_old(post) or not text:
            print("Skipped post", post["id"], "(too old, or no text such as a photo-only post)")
        else:
            if sent:
                time.sleep(random.uniform(*PAUSE_SECONDS))
            if DRY_RUN:
                print("DRY RUN, would send:\n" + text)
            else:
                try:
                    call("POST", "/messages/text", {"to": CHANNEL, "body": text})
                except urllib.error.HTTPError as error:
                    print(f"WhatsApp refused post {post['id']} ({error.code}):", error.read().decode()[:300])
                    break                    # keep this post for the next run
                except (urllib.error.URLError, TimeoutError) as error:
                    print("Could not reach Whapi:", error)
                    break
            sent += 1
            state["count"] += 1
            print("Sent post", post["id"])
        state["last"] = post["id"]
        STATE_FILE.write_text(json.dumps(state))
    STATE_FILE.write_text(json.dumps(state))


if __name__ == "__main__":
    main()
