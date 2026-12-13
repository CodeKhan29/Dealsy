"""Reposts deals from a partner's public channel (with their permission) using your affiliate links."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

SOURCES = ["IHDBroadcast", "Deals_Point"]  
MAX_AGE_MINUTES = 60                  
MAX_POSTS = 3                          
STATE_FILE = Path("copy_state.json")
DISCLOSURE = "Affiliate link: we may earn a commission."
# Links to these are ignored. Every other link is sent for conversion.
BLOCKED = ["t.me", "telegram.me", "telegram.dog", "telegram.org", "wa.me", "whatsapp.com",
           "instagram.com", "facebook.com", "fb.com", "youtube.com", "youtu.be",
           "twitter.com", "x.com", "linkedin.com"]
# Posts containing these words are skipped completely
SPAM_WORDS = ["casino", "betting", "satta", "rummy", "dream11", "loan", "crypto",
              "trading signal", "earn money", "work from home", "investment plan"]
SHORTENERS = ["amzn.to", "amzn.in", "fkrt.it", "fkrt.cc", "myntr.it", "ajiio.in", "bit.ly",
              "cutt.ly", "tinyurl.com", "clnk.in", "linksredirect.com", "ekaro.in", "bitli.in"]
THEIR_TAGS = {"tag", "ascsubtag", "linkcode", "linkid", "ref", "ref_", "affid", "affextparam1",
              "affextparam2", "affiliate_id", "aff_id", "subid", "clickid"}
URL_RE = re.compile(r"https?://\S+")
PRICE_RE = re.compile(r"₹|\bRs\.?\s?\d|\bINR\b|@\s?\d{2,}", re.I)


class ChannelPage(HTMLParser):
    """Collects posts (id, text, links, photo) from https://t.me/s/<channel>."""

    def __init__(self):
        super().__init__()
        self.posts, self.depth = [], 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if a.get("data-post"):
            self.posts.append({"id": int(a["data-post"].split("/")[-1]), "text": "", "links": [], "photo": None, "time": None})
            self.depth = 0
        if not self.posts:
            return
        post = self.posts[-1]
        if tag == "time" and a.get("datetime") and not post["time"]:
            post["time"] = a["datetime"]
        if "tgme_widget_message_photo_wrap" in classes:
            found = re.search(r"background-image:url\('([^']+)'\)", a.get("style") or "")
            if found:
                post["photo"] = found.group(1)
        if self.depth:
            if tag == "br":
                post["text"] += "\n"
            if tag == "a" and (a.get("href") or "").startswith("http"):
                post["links"].append(a["href"])
            if tag == "div":
                self.depth += 1
        elif tag == "div" and "tgme_widget_message_text" in classes:
            self.depth = 1

    def handle_endtag(self, tag):
        if tag == "div" and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth:
            self.posts[-1]["text"] += data


def host_in(url, domains):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def expand(url):
    """Follow short links to the real page. Any store is fine."""
    for _ in range(4):
        wrapped = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("url")
        if wrapped and wrapped[0].startswith("http") and host_in(url, SHORTENERS):
            url = wrapped[0]
            continue
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=30) as response:
                final = response.geturl()
                page = response.read(500000).decode("utf-8", "ignore")
        except urllib.error.HTTPError as error:
            final, page = error.url, ""
        except (urllib.error.URLError, TimeoutError) as error:
            print("Could not open", url, error)
            return url
        if final != url:
            url = final
            continue
        # Some short links show an in-between page: look for a Myntra product address in it
        if not host_in(url, ["myntra.com"]):
            page = urllib.parse.unquote(page.replace("\\u002F", "/").replace("\\/", "/"))
            product = re.search(r"https?://(?:www\.)?myntra\.com/[^\s\"'<>?&]*?\d{5,}(?:/buy)?", page)
            if product:
                return product.group(0)
        return url
    return url


def clean(url):
    """Remove the other channel's affiliate tags."""
    parts = urllib.parse.urlsplit(url)
    if host_in(url, ["amazon.in"]):
        product = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", parts.path)
        if product:
            return f"https://www.amazon.in/dp/{product.group(1)}"
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in THEIR_TAGS and not k.lower().startswith("utm_")]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query), fragment=""))


def convert(url):
    request = urllib.request.Request(
        "https://developers.cuelinks.com/pub_api/v3/links/convert",
        data=json.dumps({"url": url, "shorten": True}).encode(),
        headers={"Authorization": f"Token {os.environ['CUELINKS_API_KEY']}",
                 "Content-Type": "application/json", "User-Agent": "deals-bot/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)["data"]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as error:
        print("Cuelinks failed:", error)
        return None
    return (data.get("short_url") or data["tracking_url"]) if data.get("affiliated") else None


def earnkaro(url):
    """Backup converter, used when Cuelinks can't earn from a link."""
    key = os.environ.get("EARNKARO_API_KEY")
    if not key:
        return None
    request = urllib.request.Request(
        "https://ekaro-api.affiliaters.in/api/converter/public",
        data=json.dumps({"deal": url, "convert_option": "convert_only"}).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "User-Agent": "deals-bot/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        print("EarnKaro failed:", error)
        return None
    text = result.get("data")
    found = URL_RE.search(text) if result.get("success") and isinstance(text, str) else None
    if not found or found.group(0) == url:
        print("EarnKaro did not convert:", str(result)[:300])
        return None
    return found.group(0)


def build(post):
    """New message text with your links. Links that can't be converted are dropped; None if none work."""
    lowered = post["text"].lower()
    if any(re.search(r"\b" + re.escape(w) + r"\b", lowered) for w in SPAM_WORDS):
        print("Skipped as spam:", post["id"])
        return None
    found = [u.rstrip(").,") for u in URL_RE.findall(post["text"])] + post["links"]
    links, amazon = [], False
    for url in dict.fromkeys(found):
        if host_in(url, BLOCKED):
            continue
        mine, store_url = earnkaro(url), None   # EarnKaro takes short links as they are
        if not mine:
            store_url = expand(url)
            if host_in(store_url, BLOCKED):
                continue
            mine = convert(clean(store_url))
        if not mine:
            print("Dropped link (EarnKaro and Cuelinks both failed):", url)
            continue
        amazon = amazon or host_in(store_url or url, ["amazon.in", "amzn.to", "amzn.in"])
        if mine not in links:
            links.append(mine)
    if not links:
        return None
    lines = []
    for line in post["text"].splitlines():
        line = URL_RE.sub("", line).strip()
        # drop their promos, and prices on Amazon deals (Amazon only allows prices from its API)
        if not line or re.search(r"@[A-Za-z]\w{3,}|\bjoin\b", line, re.I) or (amazon and PRICE_RE.search(line)):
            continue
        lines.append(line)
    body = "\n".join(lines)[:700] or "🔥 Deal"
    return "\n".join([body, ""] + [f"👉 {u}" for u in links] + ["", DISCLOSURE])


def telegram(method, **fields):
    data = urllib.parse.urlencode(fields).encode()
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30).close()


def send(text, photo):
    chat = os.environ["TELEGRAM_CHANNEL"]
    if photo and len(text) <= 1024:
        try:
            return telegram("sendPhoto", chat_id=chat, photo=photo, caption=text)
        except urllib.error.HTTPError:
            pass
    telegram("sendMessage", chat_id=chat, text=text)


def too_old(post):
    if not MAX_AGE_MINUTES or not post.get("time"):
        return False
    try:
        posted = datetime.fromisoformat(post["time"])
    except ValueError:
        return False
    return datetime.now(timezone.utc) - posted > timedelta(minutes=MAX_AGE_MINUTES)


def fetch_posts(source):
    request = urllib.request.Request(f"https://t.me/s/{source}", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        page = ChannelPage()
        page.feed(response.read().decode("utf-8"))
    return sorted(page.posts, key=lambda p: p["id"])


def main():
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    if not isinstance(state, dict):          # older single-channel file
        state = {SOURCES[0]: state}
    for source in SOURCES:
        try:
            posts = fetch_posts(source)
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"[{source}] could not be read:", error)
            continue
        if not posts:
            print(f"[{source}] no posts found. Check the username, and that the channel is public.")
            continue
        if source not in state:
            state[source] = posts[-1]["id"]
            STATE_FILE.write_text(json.dumps(state))
            print(f"[{source}] first run: will copy deals posted from now on.")
            continue
        sent = 0
        for post in (p for p in posts if p["id"] > state[source]):
            if sent >= MAX_POSTS:
                break
            if too_old(post):
                print(f"[{source}] skipped post", post["id"], "(older than", MAX_AGE_MINUTES, "minutes)")
                state[source] = post["id"]
                STATE_FILE.write_text(json.dumps(state))
                continue
            text = build(post)
            if text:
                send(text, post["photo"])
                sent += 1
                print(f"[{source}] copied post", post["id"])
            else:
                print(f"[{source}] skipped post", post["id"], "(no link that can earn for you)")
            state[source] = post["id"]
            STATE_FILE.write_text(json.dumps(state))


if __name__ == "__main__":
    main()
