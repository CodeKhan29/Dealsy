"""Posts new Cuelinks offers to a Telegram channel. One run = up to MAX_POSTS posts."""
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

OFFERS_URL = "https://developers.cuelinks.com/pub_api/v3/offers"
STATE_FILE = Path("posted.json")
IST = timezone(timedelta(hours=5, minutes=30))

# Settings you can change
MAX_POSTS = 1            # posts per run
MIN_PERCENT_OFF = 0      # skip offers with a known discount below this
KEYWORDS = []            # e.g. ["headphone", "shoes"]; empty = everything
CATEGORIES = ['Baby & Kids', 'Books', 'Credit Card', 'Electronics', 'Fashion', 'Finance', 'Food & Grocery', 'Grocery & Food', 'Health & Beauty', 'Home & Kitchen', 'Mobiles', 'Sports', 'Travel']   # exact category names; empty = all
DISCLOSURE = "Affiliate link: we may earn a commission."


def get_json(request):
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch_offers(api_key):
    query = urllib.parse.urlencode({"sort": "created_at", "order": "desc", "per_page": 200})
    request = urllib.request.Request(
        f"{OFFERS_URL}?{query}",
        headers={"Authorization": f"Token {api_key}", "User-Agent": "deals-bot/1.0"},
    )
    return get_json(request)["data"]


def wanted(offer, posted, today):
    if offer["id"] in posted or not offer.get("tracking_url"):
        return False
    if offer.get("end_date") and offer["end_date"] < today:
        return False
    percent = offer.get("percent_off")
    if percent is not None and float(percent) < MIN_PERCENT_OFF:
        return False
    names = {c["name"].lower() for c in offer.get("categories") or []}
    if CATEGORIES and not names & {c.lower() for c in CATEGORIES}:
        return False
    text = f"{offer.get('title', '')} {offer.get('campaign_name', '')}".lower()
    return not KEYWORDS or any(word.lower() in text for word in KEYWORDS)

def allowed_campaigns(api_key):
    """IDs of Indian campaigns you can earn from."""
    base = OFFERS_URL.replace("/offers", "")
    headers = {"Authorization": f"Token {api_key}", "User-Agent": "deals-bot/1.0"}

    def get(path):
        return get_json(urllib.request.Request(base + path, headers=headers))

    india = next(c["id"] for c in get("/countries")["data"] if c["iso"] == "IN")
    ids = set()
    for status in ("open", "approved"):
        page = 1
        while page:
            result = get(f"/campaigns?country_id={india}&access_status={status}&per_page=500&page={page}")
            ids.update(c["id"] for c in result["data"])
            page = result["meta"]["next_page"]
    return ids
    
def format_post(offer):
    store = offer.get("campaign_name") or "Deal"
    lines = [f"🔥 {store}", offer["title"]]
    # Amazon prices must come from Amazon's own API, so never show them from this feed
    is_amazon = "amazon" in store.lower()
    if offer.get("discount_price") and not is_amazon:
        lines.append(f"Deal price: ₹{float(offer['discount_price']):,.0f}")
    if offer.get("coupon_code"):
        lines.append(f"Code: {offer['coupon_code']}")
    if offer.get("end_date"):
        lines.append(f"Valid till: {offer['end_date']}")
    lines += ["", f"👉 {offer['tracking_url']}", "", DISCLOSURE]
    return "\n".join(lines)


def send(token, chat_id, text):
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    get_json(urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data))


def main():
    api_key = os.environ["CUELINKS_API_KEY"]
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHANNEL"]
    posted = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else []
    today = datetime.now(IST).date().isoformat()
    print("Categories:", sorted({c["name"] for o in fetch_offers(api_key) for c in o.get("categories") or []}))

    allowed = allowed_campaigns(api_key)
    fresh = [o for o in fetch_offers(api_key)
             if o["campaign_id"] in allowed and wanted(o, set(posted), today)]
    for offer in fresh[:MAX_POSTS]:
        send(token, chat_id, format_post(offer))
        posted.append(offer["id"])
        STATE_FILE.write_text(json.dumps(posted[-5000:]))
        print("Posted offer", offer["id"])
    if not fresh:
        print("Nothing new to post")


if __name__ == "__main__":
    main()
