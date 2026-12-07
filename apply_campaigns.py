"""Applies for Cuelinks campaigns of the stores listed below. Run by hand."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://developers.cuelinks.com/pub_api/v3/campaigns"
STORES = ["flipkart", "myntra", "ajio", "nykaa"]
ABOUT = "Organic posts of deals in my own Telegram channel, with an affiliate disclosure. No paid ads or cashback."


def call(url, data=None):
    headers = {"Authorization": f"Token {os.environ['CUELINKS_API_KEY']}",
               "User-Agent": "deals-bot/1.0", "Content-Type": "application/json"}
    body = json.dumps(data).encode() if data else None
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=30) as r:
        return json.load(r)


def main():
    countries = call(BASE.replace("/campaigns", "/countries"))["data"]
    india = next(c["id"] for c in countries if c["iso"] == "IN")
    for store in STORES:
        query = urllib.parse.urlencode({"q": store, "per_page": 100, "country_id": india})
        found = call(f"{BASE}?{query}")["data"]
        if not found:
            print(f"{store}: no campaign found")
        for c in found:
            name, status = c["name"], c.get("access_status")
            if not c.get("social_media_publishers_allowed"):
                print(f"{name}: social media not allowed, skipped")
            elif status not in ("not_applied", "selected"):
                print(f"{name}: status is '{status}', nothing to do")
            else:
                try:
                    call(f"{BASE}/{c['id']}/request_access", {"promotion_details": ABOUT})
                    print(f"{name}: APPLIED")
                except urllib.error.HTTPError as e:
                    print(f"{name}: failed ({e.code}) {e.read().decode()[:200]}")
                    if e.code == 429:
                        return


if __name__ == "__main__":
    main()
