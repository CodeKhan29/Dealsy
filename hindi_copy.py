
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
HI_DISCLOSURE = ""  
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")   # optional: without it the old plain translation is used
AI_MODEL = "claude-haiku-5-5"
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")         # free key from aistudio.google.com (optional)
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "")         # leave empty: the script picks a current Flash-Lite/Flash model
GLOSSARY = {                                    # brand names written the way Hindi readers say them; add your own
    "Myntra": "मिंत्रा", "Amazon": "अमेज़न", "Flipkart": "फ्लिपकार्ट", "Ajio": "अजियो",
    "Nykaa": "नायका", "Meesho": "मीशो", "Croma": "क्रोमा", "Tata CLiQ": "टाटा क्लिक",
}
STYLE = (
    "You rewrite Indian shopping-deal posts from English into the casual Hindi people actually speak and "
    "write in WhatsApp and Telegram (Hinglish in Devanagari script). Rules:\n"
    "1. Use simple everyday Hindi. Never use formal or bookish Hindi (say 'छूट' or 'डिस्काउंट', not 'रियायत'; "
    "'ऑफर', not 'प्रस्ताव').\n"
    "2. Common English words stay as English words but written in Devanagari, not translated: "
    "डील, ऑफर, सेल, डिस्काउंट, कूपन, कोड, प्राइस, ऑर्डर, फ्री, डिलीवरी, कैशबैक, ऐप, लिंक, स्टॉक, लूट, बेस्ट, लोडेड, "
    "शूज़, टी-शर्ट, फोन, वॉच, बैग etc.\n"
    "3. Brand and platform names are written in Devanagari, never translated. Use these spellings: "
    + ", ".join(f"{k}={v}" for k, v in GLOSSARY.items()) + ". Do the same for any other brand.\n"
    "4. Keep every emoji, number, price, ₹, %, coupon code and line break exactly as they are. "
    "Keep the same number of lines and blank lines.\n"
    "5. Tokens like [[L1]] are links. Copy each one exactly, in the same place on the same line.\n"
    "6. Do not add or remove information. Output only the rewritten post, nothing else."
)
PREFIXES = {                                    # fixed labels from the offers posts; codes stay untouched
    "Deal price:": "डील कीमत:",
    "Code:": "कोड:",
    "Valid till:": "वैध तारीख तक:",
}


# Free mode: formal words Google tends to produce -> what people actually say. Add your own as you spot them.
CASUAL = {
    "सौदा": "डील", "सौदे": "डील", "बिक्री": "सेल", "प्रस्ताव": "ऑफर", "रियायत": "डिस्काउंट", "छूट": "डिस्काउंट",
    "कीमत": "प्राइस", "मूल्य": "प्राइस", "आदेश": "ऑर्डर", "नि:शुल्क": "फ्री", "निःशुल्क": "फ्री", "मुफ़्त": "फ्री", "मुफ्त": "फ्री",
    "वितरण": "डिलीवरी", "प्रतिशत": "%", "उपलब्ध": "अवेलेबल", "अधिकतम": "मैक्स", "न्यूनतम": "मिनिमम",
    "खरीदें": "खरीदो", "क्लिक करें": "क्लिक करो", "यहां": "यहाँ", "भंडार": "स्टॉक", "सीमित समय": "लिमिटेड टाइम",
    "कूपन कोड": "कूपन कोड", "नकद वापसी": "कैशबैक", "वापस नकद": "कैशबैक", "लिंक": "लिंक",
}


def to_devanagari(word):
    """Writes an English word in Devanagari (not translated). Free Google input-tools; returns the word unchanged on failure."""
    try:
        query = urllib.parse.urlencode({"text": word, "itc": "hi-t-i0-und", "num": 1, "cp": 0, "cs": 1,
                                        "ie": "utf-8", "oe": "utf-8"})
        with urllib.request.urlopen(f"https://inputtools.google.com/request?{query}", timeout=15) as response:
            data = json.load(response)
        return data[1][0][1][0] if data[0] == "SUCCESS" else word
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError):
        return word


def casual(text):
    for brand, hindi in GLOSSARY.items():                 # brand names Google left in English
        text = re.sub(re.escape(brand), hindi, text, flags=re.I)
    for formal, easy in CASUAL.items():
        text = text.replace(formal, easy)
    # any English word still left (brand/product names, common words) is written in Hindi script, not translated;
    # coupon codes (ALL CAPS or with digits) stay as they are
    def fix(match):
        word = match.group(0)
        return word if word.isupper() or len(word) < 2 else to_devanagari(word)
    return re.sub(r"\b[A-Za-z][a-z]+\b", fix, text)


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


def translate_line(line):
    """Translates the words in a line and leaves every link exactly where it is."""
    parts = re.split(r"(https?://\S+)", line)
    out = []
    for part in parts:
        if part.startswith("http") or not re.search(r"[A-Za-z]{2}", part):
            out.append(part)
        else:
            lead = part[:len(part) - len(part.lstrip())]
            trail = part[len(part.rstrip()):]
            out.append(lead + casual(to_hindi(part.strip())) + trail)
    return "".join(out)


def _claude(hidden):
    body = json.dumps({"model": AI_MODEL, "max_tokens": 2000, "system": STYLE,
                       "messages": [{"role": "user", "content": hidden}]}).encode()
    request = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        blocks = json.load(response)["content"]
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()


_gemini_model = []


def _pick_gemini_model():
    """Uses GEMINI_MODEL if set, otherwise asks Google which models exist and takes a Flash-Lite, then a Flash one."""
    if GEMINI_MODEL:
        return GEMINI_MODEL
    if not _gemini_model:
        request = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                                         headers={"x-goog-api-key": GEMINI_KEY})
        with urllib.request.urlopen(request, timeout=30) as response:
            models = json.load(response).get("models", [])
        names = [m["name"].split("/")[-1] for m in models
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        stable = [n for n in names if "preview" not in n and "exp" not in n and "latest" not in n]
        for word in ("flash-lite", "flash"):
            found = sorted((n for n in stable if word in n and "image" not in n and "tts" not in n), reverse=True)
            if found:
                _gemini_model.append(found[0])
                break
        else:
            raise ValueError("no Gemini model found")
    return _gemini_model[0]


def _gemini(hidden):
    body = json.dumps({"system_instruction": {"parts": [{"text": STYLE}]},
                       "contents": [{"role": "user", "parts": [{"text": hidden}]}]}).encode()
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{_pick_gemini_model()}:generateContent",
        data=body, headers={"x-goog-api-key": GEMINI_KEY, "content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.load(response)
    parts = data["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts).strip()


def ai_hindi(text):
    """Everyday-Hinglish rewrite through the Claude API. Links are hidden as [[L1]] tokens while it works."""
    links = re.findall(r"https?://\S+", text)
    hidden = text
    for number, link in enumerate(links, 1):
        hidden = hidden.replace(link, f"[[L{number}]]", 1)
    result = _claude(hidden) if ANTHROPIC_KEY else _gemini(hidden)
    result = result.strip().strip("`").strip()
    # safety checks: every link token present once, same line count, otherwise do not trust it
    for number in range(1, len(links) + 1):
        if result.count(f"[[L{number}]]") != 1:
            raise ValueError("link token lost")
    if "[[L" in re.sub(r"\[\[L\d+\]\]", "", result):
        raise ValueError("stray token")
    if len(result.splitlines()) != len(hidden.splitlines()):
        raise ValueError("line count changed")
    for number, link in enumerate(links, 1):
        result = result.replace(f"[[L{number}]]", link)
    return result


def build(post):
    """Hindi version of the post, with the same links in the same places. May be empty for a photo-only post."""
    has_link = "http" in post["text"]
    if (ANTHROPIC_KEY or GEMINI_KEY) and post["text"].strip():
        try:
            clean = "\n".join(l for l in post["text"].splitlines()
                              if not l.strip().lower().startswith("affiliate link")).strip()
            text = ai_hindi(clean)
            if text and has_link and HI_DISCLOSURE:
                text += "\n\n" + HI_DISCLOSURE
            return text
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError) as error:
            print("AI rewrite failed, using plain translation:", error)
    lines, has_link = [], False
    for line in post["text"].splitlines():
        line = line.strip()
        if line.lower().startswith("affiliate link"):
            continue
        if not line:
            if lines and lines[-1]:
                lines.append("")
            continue
        has_link = has_link or "http" in line
        prefix = next((p for p in PREFIXES if line.startswith(p)), None)
        if prefix:
            lines.append(PREFIXES[prefix] + line[len(prefix):])
        else:
            lines.append(translate_line(line))
    text = "\n".join(lines).strip()
    if text and has_link and HI_DISCLOSURE:
        text += "\n\n" + HI_DISCLOSURE
    return text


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
