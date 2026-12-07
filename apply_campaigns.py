"""Applies to all Indian Cuelinks campaigns that allow social media (100 a day)."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://developers.cuelinks.com/pub_api/v3/campaigns"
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
    page = 1
    while page:
        result = call(f"{BASE}?country_id={india}&per_page=500&page={page}")
        for c in result["data"]:
            if not c.get("social_media_publishers_allowed"):
                continue
            if c.get("access_status") not in ("not_applied", "selected"):
                continue
            try:
                call(f"{BASE}/{c['id']}/request_access", {"promotion_details": ABOUT})
                print(f"{c['name']}: APPLIED")
            except urllib.error.HTTPError as e:
                print(f"{c['name']}: failed ({e.code})")
                if e.code == 429:
                    print("Daily limit reached. The rest will go in the next run.")
                    return
        page = result["meta"]["next_page"]
    print("Finished: checked every Indian campaign.")


if __name__ == "__main__":
    main()
