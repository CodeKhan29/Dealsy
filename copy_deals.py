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
DISCLOSURE = ""
STRIP_AMAZON_PRICES = False             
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
TOKEN_RE = re.compile("(\\d+)")      # marks where a link sat in the original post
PRICE_SUB = re.compile(r"(?:₹|Rs\.?|INR)\s?[\d,]+(?:\.\d+)?(?:/-)?|@\s?\d{2,}", re.I)
AMAZON_HOSTS = ["amazon.in", "amzn.to", "amzn.in"]
PRICE_RE = re.compile(r"₹|\bRs\.?\s?\d|\bINR\b|@\s?\d{2,}", re.I)


class ChannelPage(HTMLParser):
    """Collects posts from https://t.me/s/<channel>.
    post["text"] is the visible text. post["marked"] is the same text, but every link is replaced by a
    marker, so the links can later be swapped in place."""

    def __init__(self):
        super().__init__()
        self.posts, self.depth, self.anchor = [], 0, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if a.get("data-post"):
            self.posts.append({"id": int(a["data-post"].split("/")[-1]), "text": "", "marked": "",
                               "links": [], "photo": None, "time": None})
            self.depth, self.anchor = 0, None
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
                post["marked"] += "\n"
            if tag == "a" and (a.get("href") or "").startswith("http"):
                post["links"].append(a["href"])
                self.anchor = {"n": len(post["links"]) - 1, "label": ""}
            if tag == "div":
                self.depth += 1
        elif tag == "div" and "tgme_widget_message_text" in classes:
            self.depth = 1

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor and self.posts:
            label = self.anchor["label"].strip()
            shows_url = not label or label.startswith(("http", "www.")) or (
                " " not in label and "." in label and "/" in label)
            self.posts[-1]["marked"] += ("" if shows_url else label + " ") + f"{self.anchor['n']}"
            self.anchor = None
        if tag == "div" and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth:
            self.posts[-1]["text"] += data
            if self.anchor:
                self.anchor["label"] += data
            else:
                self.posts[-1]["marked"] += data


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


def convert_link(url):
    """Returns ("ok", your_link, is_amazon), ("blocked", None, False) or ("failed", None, False)."""
    if host_in(url, BLOCKED):
        return "blocked", None, False
    mine, store_url = earnkaro(url), None   # EarnKaro takes short links as they are
    if not mine:
        store_url = expand(url)
        if host_in(store_url, BLOCKED):
            return "blocked", None, False
        mine = convert(clean(store_url))
    if not mine:
        print("Dropped link (EarnKaro and Cuelinks both failed):", url)
        return "failed", None, False
    return "ok", mine, host_in(store_url or url, AMAZON_HOSTS)


def build(post):
    """The post with every link swapped for yours, kept where it was in the original.
    Links that can't be converted are dropped together with the deal text that belongs to them.
    Returns None if no link could be converted."""
    plain = post["text"]
    if any(re.search(r"\b" + re.escape(w) + r"\b", plain.lower()) for w in SPAM_WORDS):
        print("Skipped as spam:", post["id"])
        return None
    text = post.get("marked") or plain
    use_markers = bool(TOKEN_RE.search(text))
    cache = {}

    def resolve(url):
        if url not in cache:
            cache[url] = convert_link(url)
        return cache[url]

    def render(line):
        """Line with links replaced, and the status of each link found in it."""
        statuses = []

        def swap_marker(match):
            index = int(match.group(1))
            status = resolve(post["links"][index]) if index < len(post["links"]) else ("blocked", None, False)
            statuses.append(status)
            return status[1] or ""

        def swap_url(match):
            raw = match.group(0)
            url = raw.rstrip(").,")
            status = resolve(url)
            statuses.append(status)
            return (status[1] or "") + raw[len(url):]

        pattern, swap = (TOKEN_RE, swap_marker) if use_markers else (URL_RE, swap_url)
        return pattern.sub(swap, line), statuses

    kept_blocks, any_ok = [], False
    for block in re.split(r"\n\s*\n", text.strip()):
        rows = []
        for line in block.split("\n"):
            rendered, statuses = render(line)
            rows.append((rendered, statuses))
        kinds = [{s[0] for s in statuses} for _, statuses in rows]
        link_rows = [i for i, k in enumerate(kinds) if k & {"ok", "failed"}]
        if len(link_rows) <= 1:       # one deal per block: drop the whole block if its link failed
            if any("failed" in k for k in kinds):
                continue
            drop = set()
        else:                          # several deals in one block: drop only the lines that failed
            drop = {i for i in link_rows if "failed" in kinds[i]}
        amazon = any(st[0] == "ok" and st[2] for _, sts in rows for st in sts)
        lines = []
        for i, (line, statuses) in enumerate(rows):
            has_ok = any(st[0] == "ok" for st in statuses)
            if i in drop or (statuses and not has_ok):
                continue
            if has_ok:
                line = re.sub(r"@[A-Za-z]\w{3,}", "", line)
                if amazon and STRIP_AMAZON_PRICES:
                    line = PRICE_SUB.sub("", line)
            elif re.search(r"@[A-Za-z]\w{3,}|\bjoin\b", line, re.I) or (
                    amazon and STRIP_AMAZON_PRICES and PRICE_RE.search(line)):
                continue
            line = re.sub(r"[ \t]{2,}", " ", line).strip()
            if re.search(r"[^\W_]", line) or "http" in line:   # skip lines left with only symbols
                lines.append(line)
                any_ok = any_ok or has_ok
        if lines:
            kept_blocks.append("\n".join(lines))
    if not any_ok:
        return None
    result = "\n\n".join(kept_blocks)[:3800]
    return result + ("\n\n" + DISCLOSURE if DISCLOSURE else "")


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
