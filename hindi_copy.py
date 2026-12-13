"""Copies every new post from your own (public) English channel to a Hindi channel.
Links stay exactly the same. Only the text is translated into Hindi."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import copy_deals as base   # reuses the channel reader, age check and Telegram sender

SOURCE = os.environ.get("TELEGRAM_CHANNEL", "").lstrip("@")   # your English channel
TARGET = os.environ.get("TELEGRAM_CHANNEL_HI", "")            # your Hindi channel
STATE_FILE = Path("hindi_state.json")
MAX_POSTS = 5                                  # per run
MAX_AGE_MINUTES = 0                            # 0 = copy every post, however old
base.MAX_AGE_MINUTES = MAX_AGE_MINUTES
HI_DISCLOSURE = "एफिलिएट लिंक: हम कमीशन कमा सकते हैं।"   # "" to leave it out
PREFIXES = {                                    # fixed labels from the offers posts; codes stay untouched
    "Deal price:": "डील कीमत:",
    "Code:": "कोड:",
    "Valid till:": "वैध तारीख तक:",
}


def to_hindi(text):
    query = urllib.parse.urlencode({"client": "gtx", "sl": "en", "tl": "hi", "dt": "t", "q": text})
    request = urllib.request.Request(f"https://translate.googleapis.com/translate_a/single?{query}",
                                     headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        pieces = json.load(response)[0]
    result = "".join(piece[0] for piece in pieces if piece and piece[0])
    if not result.strip():
        raise ValueError("empty translation")
    return result


def build(post):
    """Hindi message with the same links. May be empty for a photo-only post."""
    links = list(dict.fromkeys(post["links"])) or list(dict.fromkeys(
        u.rstrip(").,") for u in base.URL_RE.findall(post["text"])))
    lines = []
    for line in post["text"].splitlines():
        line = base.URL_RE.sub("", line).replace("👉", "").strip()
        if not line or line.lower().startswith("affiliate link"):
            continue
        prefix = next((p for p in PREFIXES if line.startswith(p)), None)
        if prefix:
            lines.append(PREFIXES[prefix] + line[len(prefix):])
        elif re.search(r"[A-Za-z]{2}", line):
            lines.append(to_hindi(line))
        else:
            lines.append(line)
    sections = ["\n".join(lines)] if lines else []
    if links:
        sections.append("\n".join(f"👉 {u}" for u in links))
        if HI_DISCLOSURE:
            sections.append(HI_DISCLOSURE)
    return "\n\n".join(sections)


def send(text, photo):
    if photo and len(text) <= 1024:
        try:
            return base.telegram("sendPhoto", chat_id=TARGET, photo=photo, caption=text)
        except urllib.error.HTTPError:
            pass
    base.telegram("sendMessage", chat_id=TARGET, text=text)


def main():
    if not SOURCE or not TARGET:
        raise SystemExit("Set the TELEGRAM_CHANNEL and TELEGRAM_CHANNEL_HI secrets.")
    posts = base.fetch_posts(SOURCE)
    if not posts:
        raise SystemExit("No posts found. Is your English channel public?")
    if not STATE_FILE.exists():
        STATE_FILE.write_text(json.dumps(posts[-1]["id"]))
        print("First run: will translate posts made from now on.")
        return
    last, sent = json.loads(STATE_FILE.read_text()), 0
    for post in (p for p in posts if p["id"] > last):
        if sent >= MAX_POSTS:
            break
        if base.too_old(post):
            print("Skipped post", post["id"], "(too old)")
        else:
            try:
                text = build(post)
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                print("Translation failed, will retry next run:", error)
                return
            if text or post["photo"]:
                send(text, post["photo"])
                sent += 1
                print("Posted in Hindi:", post["id"])
            else:
                print("Skipped post", post["id"], "(nothing to copy, such as a video-only post)")
        STATE_FILE.write_text(json.dumps(post["id"]))
        last = post["id"]


if __name__ == "__main__":
    main()
