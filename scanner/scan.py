#!/usr/bin/env python3
"""Hourly stock-watch scanner. Runs free on GitHub Actions, no AI model involved.

Collects prices, headlines and crowd sentiment for the stocks in watchlist.json,
classifies each headline with keyword rules, combines the signals into a score
with time decay, writes docs/data.json for the site, and sends Telegram alerts.
"""
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data.json"
STATE = ROOT / "docs" / "state.json"      # the scanner's own bookkeeping; the site never downloads it
ANALYSIS = ROOT / "docs" / "analysis.json"
WATCH = ROOT / "watchlist.json"
UA = {"User-Agent": "Mozilla/5.0 (personal stock-watch bot)"}
IL = ZoneInfo("Asia/Jerusalem")

# Forecast settings. These are starting values: once a day the scanner replays the past weeks with
# nearby values and moves to a setting that would have forecast better (see tune()).
DEFAULT_PARAMS = {
    "half_life": 3.0,     # days until a headline loses half its influence
    "threshold": 1.5,     # score needed before calling a direction instead of "flat"
    "momentum": 0.6,      # weight of the 5-day price trend (negative = bet on a reversal)
    "priced_in": 0.5,     # how much of the score is kept after the stock already moved sharply today
}
PARAM_GRID = {"half_life": [2.0, 3.0, 5.0], "threshold": [1.0, 1.5, 2.0, 2.5],
              "momentum": [-0.6, 0.0, 0.6, 1.0], "priced_in": [0.5, 0.75, 1.0]}
PARAM_HE = {"half_life": "קצב דעיכת החדשות (ימים)", "threshold": "סף להכרעה על כיוון",
            "momentum": "משקל המומנטום", "priced_in": "החלק שנשאר מהציון אחרי תנועה חדה"}
PARAMS = dict(DEFAULT_PARAMS)
TUNE_DAYS = 45            # trading days replayed
TUNE_MIN_CALLS = 40       # directional calls a setting must make in the replay to be trusted
TUNE_MARGIN = 0.05        # a new setting must beat the current one by this much
BIG_MOVE_PCT = 4.0        # daily move that triggers an alert
MAX_EVENTS = 400
MAX_FORECASTS = 600
DIGEST_HOURS = (9, 13, 17, 22)   # Israel time
UNEXPLAINED_PCT = 3.0     # a move this big with no stored reason is investigated
FORECAST_HOUR = 9         # Israel time: the day's recorded forecast is made at the first run after this hour
MODEL_DAILY_CAP = 110     # headline-reading calls per day (the free allowance is 150)
MIN_SAMPLES = 8           # forecasts of one signal type needed before its weight is adjusted

# Language model for reading headlines and writing the daily analysis. Any provider with an
# OpenAI-compatible endpoint works; the first one whose key is set as a repository secret is used.
# Without a key, or when the call fails, the keyword rules below take over.
LLM_PROVIDERS = [
    {"env": "GEMINI_API_KEY", "name": "Gemini", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
     "fast": ["flash-lite", "flash"], "strong": ["flash", "flash-lite"]},
    {"env": "GROQ_API_KEY", "name": "Groq", "base": "https://api.groq.com/openai/v1",
     "fast": ["instant", "8b", "llama"], "strong": ["versatile", "70b", "llama"]},
    {"env": "LLM_API_KEY", "name": "custom", "base": os.environ.get("LLM_BASE_URL", ""), "fast": [""], "strong": [""]},
]
LLM_SKIP = ("embed", "tts", "image", "audio", "live", "vision", "guard", "whisper", "aqa", "veo", "imagen",
            "robotics", "computer", "speech", "translate", "learnlm", "omni", "decision")
LLM = {}                     # provider and model names chosen for this run (kept in state.json for the day)
CLASSIFY_MODELS, THESIS_MODELS = "fast", "strong"
CLASSIFY_BATCH = 20          # headlines per model call
CLASSIFY_MAX_CALLS = 3       # per run
THESIS_MAX_PER_RUN = 8
CLAUDE_THESIS_DAYS = 3       # a thesis written by Claude is kept this long before the free model may replace it
CATEGORIES = ("banks", "ai", "defense", "tech", "chips", "aviation", "other")
TYPE_LABELS = {
    "earnings": "דוחות ותחזיות", "deal": "רכישה או מיזוג", "contract": "חוזה או הזמנה", "legal": "תביעה או רגולציה",
    "dilution": "גיוס הון או מכירת מניות", "analyst": "המלצת אנליסטים", "management": "שינוי בהנהלה",
    "ipo": "הנפקה", "product": "מוצר או אבן דרך", "statement": "הצהרת הנהלה", "macro": "מאקרו", "geopolitics": "גיאופוליטיקה", "other": "חדשות",
}
NEGATIONS = ["denies", "denied", "rejects", "no plans", "not ", "cancels", "cancelled", "canceled", "scraps",
             "calls off", "מכחיש", "הכחיש", "בוטל", "ביטלה", "מבטלת", "לא "]
AMOUNT_RE = re.compile(r"\d[\d.,]*\s?(billion|bn\b|מיליארד)", re.I)

# ---- event rules -----------------------------------------------------------
# dir: +1 pushes the price up, -1 down, 0 unclear. weight: 1 (minor) .. 5 (major).
COMPANY_RULES = [
    {"type": "earnings", "label": "תוצאות טובות מהצפוי", "dir": 1, "weight": 4,
     "kw": ["beats estimates", "tops estimates", "raises guidance", "raises forecast",
            "היכתה את התחזיות", "העלתה תחזית", "מעלה תחזית"]},
    {"type": "earnings", "label": "תוצאות חזקות", "dir": 1, "weight": 3,
     "kw": ["record profit", "record revenue", "profit jumps", "profit rises", "revenue surges",
            "רווח שיא", "תוצאות שיא", "זינוק ברווח", "עלייה ברווח", "הרווח זינק", "הרווח עלה"]},
    {"type": "earnings", "label": "תוצאות חלשות", "dir": -1, "weight": 4,
     "kw": ["misses estimates", "cuts guidance", "cuts forecast", "profit warning", "profit falls",
            "profit drops", "אזהרת רווח", "הורידה תחזית", "ירידה ברווח", "הרווח ירד", "עברה להפסד"]},
    {"type": "deal", "label": "רכישה או מיזוג", "dir": 1, "weight": 3,
     "kw": ["to acquire", "acquires", "acquisition", "merger", "takeover", "buys stake",
            "רוכשת", "רכישת", "מיזוג", "תרכוש", "רכשה"]},
    {"type": "contract", "label": "חוזה או הזמנה גדולה", "dir": 1, "weight": 3,
     "kw": ["wins contract", "awarded", "contract worth", "order worth", "signs deal", "partnership",
            "זכתה בחוזה", "חוזה בהיקף", "הזמנה בהיקף", "עסקת ענק", "חתמה על הסכם", "שיתוף פעולה"]},
    {"type": "legal", "label": "תביעה, חקירה או רגולציה", "dir": -1, "weight": 3,
     "kw": ["lawsuit", "sued", "probe", "investigation", "antitrust", "fined", "subpoena",
            "תביעה", "חקירה", "קנס", "תובענה ייצוגית", "הגבלים"]},
    {"type": "dilution", "label": "גיוס הון או מכירת מניות", "dir": -1, "weight": 2,
     "kw": ["secondary offering", "share sale", "lock-up", "lockup", "insider sells", "dilution",
            "הנפקת מניות", "הצעת מכר", "בעלי עניין מכרו", "דילול"]},
    {"type": "analyst", "label": "שדרוג אנליסטים", "dir": 1, "weight": 2,
     "kw": ["upgrade", "raises price target", "raises target", "outperform", "overweight",
            "העלאת המלצה", "העלה את מחיר היעד", "תשואת יתר"]},
    {"type": "analyst", "label": "הורדת המלצה", "dir": -1, "weight": 2,
     "kw": ["downgrade", "cuts price target", "lowers target", "underperform", "underweight",
            "הורדת המלצה", "הוריד את מחיר היעד", "תשואת חסר"]},
    {"type": "management", "label": "שינוי בהנהלה", "dir": -1, "weight": 2,
     "kw": ["ceo resigns", "steps down", "ousted", "cfo leaves", "התפטר", "פורש מתפקידו", "מנכ\"ל חדש"]},
    {"type": "ipo", "label": "התקדמות להנפקה", "dir": 0, "weight": 4,
     "kw": ["files for ipo", "ipo date", "ipo price", "prices ipo", "to go public", "s-1",
            "תשקיף", "מועד ההנפקה", "מחיר ההנפקה", "אישרה את ההנפקה", "הנפקה בבורסה"]},
    # What a CEO, founder or controlling shareholder says in public can move the stock by itself
    # (lesson of 7.12.2026: the Anthropic CEO's post backing a conditional global AI pause).
    {"type": "statement", "label": "הצהרת הנהלה", "dir": 0, "weight": 3,
     "kw": ["ceo says", "ceo said", "ceo warns", "ceo calls for", "founder says", "chairman says", "in a post on x",
            "posted on x", "wrote on x", "tweeted", "in an interview", "testif", "open letter", "essay",
            "מנכ\"ל", "היו\"ר", "המייסד", "בעל השליטה", "בראיון", "צייץ", "פוסט ב-x", "במכתב"]},
    {"type": "statement", "label": "הצהרה על עצירה או האטה", "dir": -1, "weight": 4,
     "kw": ["calls for a pause", "backs a pause", "backs pause", "supports a pause", "global pause", "moratorium",
            "calls to halt", "urges slowdown", "קורא להשהות", "תומך בהשהיה", "הפסקה עולמית", "השהיה עולמית"]},
    {"type": "product", "label": "מוצר או אבן דרך", "dir": 1, "weight": 2,
     "kw": ["launches", "unveils", "releases new", "breakthrough", "השיקה", "חשפה", "פריצת דרך"]},
]
# Macro headlines are stored once; "effect" says which way each category leans.
MACRO_RULES = [
    {"type": "macro", "label": "הורדת ריבית", "weight": 3,
     "kw": ["cuts rates", "cut rates", "cuts interest", "lowers rates", "lowered rates",
            "הוריד את הריבית", "הורידה את הריבית", "מוריד את הריבית"],
     "need": ["fed", "federal reserve", "fomc", "bank of israel", "בנק ישראל", "הפד", "הנגיד"],
     "effect": {"banks": -1, "ai": 1, "tech": 1, "chips": 1, "aviation": 1}},
    {"type": "macro", "label": "העלאת ריבית", "weight": 3,
     "kw": ["raises rates", "raised rates", "hikes rates", "raises interest", "lifts rates",
            "העלה את הריבית", "העלתה את הריבית", "מעלה את הריבית"],
     "need": ["fed", "federal reserve", "fomc", "bank of israel", "בנק ישראל", "הפד", "הנגיד"],
     "effect": {"banks": 1, "ai": -1, "tech": -1, "chips": -1, "aviation": -1}},
    {"type": "geopolitics", "label": "הסלמה ביטחונית", "weight": 3,
     "kw": ["escalation", "missile attack", "strikes on", "war with", "הסלמה", "מתקפת טילים", "מלחמה עם"],
     "effect": {"banks": -1, "defense": 1, "aviation": -1}},
    {"type": "geopolitics", "label": "רגיעה ביטחונית", "weight": 3,
     "kw": ["ceasefire", "truce", "peace deal", "הפסקת אש", "הסכם שלום", "רגיעה"],
     "effect": {"banks": 1, "defense": -1, "aviation": 1}},
    {"type": "macro", "label": "מגבלות יצוא שבבים", "weight": 3,
     "kw": ["chip export", "export controls", "export curbs", "מגבלות יצוא"],
     "effect": {"ai": -1, "tech": -1, "chips": -1}},
]
QUALITY = {  # how much a source counts
    "reuters": 1.0, "bloomberg": 1.0, "wsj": 1.0, "wall street journal": 1.0, "financial times": 1.0,
    "cnbc": 0.9, "globes": 1.0, "גלובס": 1.0, "calcalist": 1.0, "כלכליסט": 1.0, "themarker": 1.0,
    "דה מרקר": 1.0, "bizportal": 0.9, "ביזפורטל": 0.9, "ynet": 0.8, "sec.gov": 1.0, "maya": 1.0,
    "barron": 0.9, "marketwatch": 0.8, "yahoo": 0.8, "times of israel": 0.8, "ice": 0.7,
}
DEFAULT_QUALITY = 0.6
DIR_HE = {"up": "צפויה לעלות", "down": "צפויה לרדת", "flat": "ללא כיוון ברור"}


# ---- helpers ---------------------------------------------------------------
def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def aware(t):
    """Price sources sometimes return timestamps without a time zone; treat those as UTC."""
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def parse_iso(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def source_quality(source):
    s = (source or "").lower()
    for key, q in QUALITY.items():
        if key in s:
            return q
    return DEFAULT_QUALITY


def match_rule(text, rules):
    t = text.lower()
    best = None
    for r in rules:
        if "need" in r and not any(k in t for k in r["need"]):
            continue
        if any(k in t for k in r["kw"]) and (best is None or r["weight"] > best["weight"]):
            best = r
    return best


def impact_word(d):
    return "up" if d > 0 else "down" if d < 0 else "flat"


# ---- data sources (each returns plain data; failures return empty) ----------
def fetch_prices(ticker):
    """Daily closes for the last 3 months: list of (datetime, close), currency."""
    import yfinance as yf
    tk = yf.Ticker(ticker)
    hist = tk.history(period="3mo", interval="1d", auto_adjust=False)
    closes = [(idx.to_pydatetime(), float(c)) for idx, c in hist["Close"].dropna().items()]
    try:
        currency = tk.fast_info["currency"]
    except Exception:
        currency = None
    intraday = []
    try:
        bars = tk.history(period="5d", interval="15m", auto_adjust=False)
        intraday = [(idx.to_pydatetime(), float(c)) for idx, c in bars["Close"].dropna().items()]
    except Exception:
        pass
    return closes, currency, intraday


def fetch_symbol(name):
    """Look a company up on Yahoo Finance: {symbol, name, exchange} or None."""
    r = requests.get("https://query2.finance.yahoo.com/v1/finance/search", headers=UA, timeout=20,
                     params={"q": name, "quotesCount": 5, "newsCount": 0})
    for q in r.json().get("quotes", []):
        if q.get("quoteType") == "EQUITY" and q.get("symbol"):
            return {"symbol": q["symbol"], "name": q.get("longname") or q.get("shortname") or name,
                    "exchange": q.get("exchDisp") or ""}
    return None


TG = {"chat": None, "claimed": False}   # chat found automatically when TELEGRAM_CHAT_ID is not set


def tg_chat():
    return os.environ.get("TELEGRAM_CHAT_ID") or TG["chat"]


def fetch_commands(offset):
    """New Telegram messages from the owner: list of (update_id, text).
    Without TELEGRAM_CHAT_ID, the first private chat that writes to the bot becomes the owner's chat."""
    token = os.environ.get("TELEGRAM_TOKEN")
    if not token:
        return []
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20,
                     params={"offset": offset + 1, "timeout": 0})
    out = []
    for u in r.json().get("result", []):
        m = u.get("message") or {}
        c = m.get("chat") or {}
        if not tg_chat() and c.get("type") == "private" and c.get("id"):
            TG["chat"], TG["claimed"] = str(c["id"]), True
        chat = tg_chat()
        if chat and str(c.get("id")) == str(chat) and m.get("text"):
            out.append((u["update_id"], m["text"].strip()))
        else:
            out.append((u["update_id"], ""))   # someone else's message: skip it but move past it
    return out


def fetch_news(query, lang):
    """Headlines from Google News RSS: list of {title, source, url, at}."""
    import feedparser
    hl, gl, ceid = ("he", "IL", "IL:he") if lang == "he" else ("en-US", "US", "US:en")
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}+when:3d&hl={hl}&gl={gl}&ceid={ceid}"
    feed = feedparser.parse(requests.get(url, headers=UA, timeout=20).content)
    out = []
    for e in feed.entries[:30]:
        src = (e.get("source") or {}).get("title", "")
        title = e.get("title", "")
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        pp = e.get("published_parsed")
        at = datetime(*pp[:6], tzinfo=timezone.utc) if pp else datetime.now(timezone.utc)
        out.append({"title": title.strip(), "source": src, "url": e.get("link", ""), "at": at})
    return out


def fetch_sentiment(symbol):
    """Stocktwits bullish/bearish tags for a US symbol: (score -100..100, tagged count) or None."""
    r = requests.get(f"https://api.stocktwits.com/api/2/streams/symbol/{symbol}.json", headers=UA, timeout=20)
    if r.status_code != 200:
        return None
    bull = bear = 0
    for m in r.json().get("messages", []):
        s = ((m.get("entities") or {}).get("sentiment") or {}).get("basic")
        bull += s == "Bullish"
        bear += s == "Bearish"
    if bull + bear < 5:
        return None
    return round(100 * (bull - bear) / (bull + bear)), bull + bear


def send_telegram(text):
    token, chat = os.environ.get("TELEGRAM_TOKEN"), tg_chat()
    if not token or not chat:
        return False
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"}, timeout=20)
    return r.status_code == 200


def llm_provider():
    for p in LLM_PROVIDERS:
        if os.environ.get(p["env"]) and p["base"]:
            return p
    return None


def llm_ready():
    return llm_provider() is not None


def choose_models(provider, kind):
    """Pick model names for "fast" or "strong" work. Names change often, so they are read from the
    provider's own list instead of being written here; LLM_MODELS_FAST / LLM_MODELS_STRONG override."""
    forced = os.environ.get("LLM_MODELS_" + kind.upper())
    if forced:
        return [m.strip() for m in forced.split(",") if m.strip()]
    r = requests.get(provider["base"] + "/models", timeout=30,
                     headers={"Authorization": "Bearer " + os.environ[provider["env"]]})
    ids = [str(m.get("id", "")).split("/")[-1] for m in r.json().get("data", [])]
    ids = [m for m in ids if m and not any(w in m.lower() for w in LLM_SKIP)]

    def version(m):
        found = re.search(r"(\d+(?:\.\d+)?)", m)
        return (float(found.group(1)) if found else 0.0, "preview" not in m and "exp" not in m)

    out = []
    for word in provider[kind]:
        hits = [m for m in ids if word in m.lower() and (kind != "strong" or word != "flash" or "lite" not in m.lower())]
        for m in sorted(hits, key=version, reverse=True)[:2]:
            if m not in out:
                out.append(m)
    return out[:4]


def ask_model(kind, system, user, max_tokens=3000):
    """One chat request to the configured provider. Returns parsed JSON, or None when unavailable."""
    provider = llm_provider()
    if not provider:
        return None
    if LLM.get("provider") != provider["name"] or kind not in LLM:
        LLM["provider"] = provider["name"]
        LLM[kind] = safe(choose_models, provider, kind, default=[]) or []
        print(f"[info] {provider['name']} models for {kind}: {LLM[kind]}")
    BUDGET["used"] += 1
    for model in LLM[kind]:
        for attempt in (1, 2):
            r = None
            try:
                r = requests.post(provider["base"] + "/chat/completions", timeout=90,
                                  headers={"Authorization": "Bearer " + os.environ[provider["env"]],
                                           "Content-Type": "application/json"},
                                  json={"model": model, "temperature": 0.1, "max_tokens": max_tokens,
                                        "messages": [{"role": "system", "content": system},
                                                     {"role": "user", "content": user}]})
                if r.status_code == 429 and attempt == 1:
                    time.sleep(15)            # per-minute limit: wait once, then move on
                    continue
                if r.status_code != 200:
                    print(f"[warn] model {model}: HTTP {r.status_code} {r.text[:200]!r}")
                    break
                text = r.json()["choices"][0]["message"]["content"]
                return json.loads(text[text.index("{"): text.rindex("}") + 1])
            except Exception as exc:
                body = f" | body={r.text[:200]!r}" if r is not None else ""
                print(f"[warn] model {model}: {exc}{body}")
                break
    return None


BUDGET = {"used": 0}   # model calls made today, kept in data.json between runs


CLASSIFY_SYSTEM = """You classify financial news headlines for a personal stock watchlist. Headlines are in Hebrew or English.
For every item decide how the news is likely to affect that company's share price. Think about what actually happened, not about which words appear: a denial, a cancelled deal, a rumor, or bad news phrased politely must be read correctly.
Return only JSON: {"items":[{"i":<index>,"relevant":<true|false>,"type":<one of: earnings, deal, contract, legal, dilution, analyst, management, statement, ipo, product, macro, geopolitics, other>,"dir":<1 up, -1 down, 0 unclear or neutral>,"weight":<1-5>,"reason":<one short Hebrew sentence: what happened and why it matters for this company>,"effects":{"banks":<-1|0|1>,"ai":<-1|0|1>,"defense":<-1|0|1>,"tech":<-1|0|1>,"chips":<-1|0|1>,"aviation":<-1|0|1>}}]}
Rules:
- relevant=false when the headline is not really about this company (a person with the same name, another firm), is a duplicate rewording of general chatter, or has no bearing on its value. For company "macro", relevant=true only for real events that move markets: central bank decisions, inflation data, war or ceasefire, export rules, large government budgets.
- weight is materiality relative to company size: 1 routine mention, 2 minor, 3 meaningful, 4 major (large contract, results far from expectations, IPO date or price set), 5 exceptional.
- Results that only match expectations are weight 2 even if called a record. An acquisition is not automatically positive for the buyer: an expensive or debt-funded one is 0 or -1.
- type "statement" is a public statement by the company's CEO, founder, chair or controlling shareholder: a post on X, an essay, an interview, testimony. Read what was actually said. A leader calling to slow, pause or restrict the company's own industry, warning about demand, hinting at dilution or a sale of shares, or changing strategy is weight 3 or more, and usually -1 even when it sounds responsible, because it lowers growth expectations. Routine promotional remarks are weight 1.
- For private or pre-IPO companies dir describes the effect on the company's value and IPO prospects.
- "effects" is required only for company "macro": the likely direction for each sector. Example: an interest-rate cut is -1 for banks (narrower margins) and 1 for ai, tech and chips; a security escalation in Israel is 1 for defense and -1 for aviation and banks.
- Never invent facts beyond the headline."""

THESIS_SYSTEM = """You write a reasoned investment thesis for one company, for a private investor's personal tracker. Write in Hebrew. This is analysis, not advice: never tell the reader to buy or sell.
Use the facts supplied (status, price statistics, recent classified headlines, sentiment, forecast track record) together with your general knowledge of the company's business. The supplied facts are newer than your knowledge and override it. Do not invent numbers or events; if the material is thin, say so.
Reason like an analyst: what the company did recently, what that shows about its direction, what the price already reflects, and what could break the story. Weigh second-order effects (how a deal is financed, when contract revenue arrives, what a rate change does to margins and to credit losses).
Return only JSON: {"score":<-100..100, overall lean>,"summary":<3-5 sentences>,"bull":[<2-4 specific points>],"bear":[<2-4 specific points>],"watch":[<2-4 concrete things that would change the view>]}"""


def refine_with_model(candidates, stocks_by_id):
    """Let the language model re-read the new headlines. Returns the events to keep."""
    calls = 0
    for start in range(0, len(candidates), CLASSIFY_BATCH):
        if calls >= CLASSIFY_MAX_CALLS or BUDGET["used"] >= MODEL_DAILY_CAP:
            break
        chunk = candidates[start:start + CLASSIFY_BATCH]
        payload = []
        for i, e in enumerate(chunk):
            st = stocks_by_id.get(e["stockId"], {})
            payload.append({"i": i, "company": st.get("nameEn") or st.get("name") or "macro",
                            "sector": st.get("category", "macro"), "status": st.get("status", ""),
                            "headline": e["title"], "source": e["source"]})
        calls += 1
        got = ask_model(CLASSIFY_MODELS, CLASSIFY_SYSTEM, json.dumps(payload, ensure_ascii=False))
        if not got:
            break   # model unavailable: the remaining headlines keep their keyword classification
        for item in got.get("items", []):
            try:
                e = chunk[int(item["i"])]
                kind = item.get("type") if item.get("type") in TYPE_LABELS else "other"
                d = max(-1, min(1, int(item.get("dir", 0))))
                w = max(1, min(5, int(item.get("weight", 1))))
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            is_macro = e["stockId"] == "macro"
            e.update(classifiedBy="model", norule=False, relevant=bool(item.get("relevant", True)), rule=kind,
                     label=TYPE_LABELS[kind], weight=w, dir=0 if is_macro else d,
                     impact=impact_word(0 if is_macro else d), summary=str(item.get("reason", ""))[:300],
                     type="macro" if is_macro else (kind if kind in ("analyst", "statement") else "news"))
            e["important"] = e["relevant"] and e["quality"] >= 0.6 and (w >= 4 or (kind == "statement" and w >= 3))
            if is_macro:
                fx = item.get("effects") or {}
                e["effects"] = {c: max(-1, min(1, int(fx.get(c, 0) or 0))) for c in CATEGORIES}
    keep = []
    for e in candidates:
        if e.get("relevant") is False or (e["stockId"] == "macro" and e.get("norule")):
            continue   # judged irrelevant, or a macro headline nobody could classify
        if e.get("norule") and e.get("classifiedBy") == "rules" and e.get("quality", 0) < 0.9:
            continue   # no model read it and no rule matched: only major press is worth keeping
        e.pop("norule", None)
        e.pop("relevant", None)
        keep.append(e)
    return keep


def daily_thesis(watch_stocks, stocks_out, events, forecasts, analysis, now):
    """Once a day, ask the model for a full written analysis of each company. Returns True if anything changed."""
    if not llm_ready() or now.astimezone(IL).hour < 7:
        return False
    today = now.astimezone(IL).date().isoformat()
    out_by_id = {s["id"]: s for s in stocks_out}
    todo = []
    for st in watch_stocks:
        cur = analysis.get(st["id"]) or {}
        at = cur.get("updatedAt")
        if at and parse_iso(at).astimezone(IL).date().isoformat() == today:
            continue
        if cur.get("source") == "claude" and at and (now - parse_iso(at)) < timedelta(days=CLAUDE_THESIS_DAYS):
            continue
        todo.append((at or "", st))
    changed = False
    for _, st in sorted(todo, key=lambda t: t[0])[:THESIS_MAX_PER_RUN]:
        o = out_by_id.get(st["id"], {})
        hist = [h["p"] for h in o.get("history", [])]
        stats = {}
        if len(hist) >= 2:
            stats = {"price": hist[-1], "currency": o.get("currency"), "change_1d_pct": o.get("changePct"),
                     "change_5d_pct": round((hist[-1] / hist[-6] - 1) * 100, 1) if len(hist) >= 6 else None,
                     "change_1m_pct": round((hist[-1] / hist[-22] - 1) * 100, 1) if len(hist) >= 22 else None,
                     "change_3m_pct": round((hist[-1] / hist[0] - 1) * 100, 1),
                     "low_3m": min(hist), "high_3m": max(hist)}
        recent = [{"date": e["at"][:10], "headline": e["title"], "kind": e.get("label", ""), "dir": e.get("dir", 0),
                   "weight": e.get("weight", 1), "note": e.get("summary", ""), "source": e.get("source", "")}
                  for e in events if e["stockId"] in (st["id"], "macro")
                  and (now - parse_iso(e["at"])) < timedelta(days=14)][:35]
        done = [f for f in forecasts if f["stockId"] == st["id"] and f.get("outcome")]
        facts = {"company": st.get("nameEn") or st["name"], "name_he": st["name"], "sector": st.get("category"),
                 "status": st.get("status"), "status_note": st.get("statusNote", ""), "exchange": st.get("exchange", ""),
                 "today": today, "price_stats": stats, "sentiment": o.get("sentiment"),
                 "short_term_forecast": o.get("forecast"),
                 "forecast_track_record": {"checked": len(done), "correct": sum(f["outcome"] == "correct" for f in done)},
                 "recent_headlines": recent}
        got = ask_model(THESIS_MODELS, THESIS_SYSTEM, json.dumps(facts, ensure_ascii=False), max_tokens=1800)
        if not got or not got.get("summary"):
            continue
        try:
            score = max(-100, min(100, int(got.get("score", 0))))
        except (TypeError, ValueError):
            score = 0
        analysis[st["id"]] = {"score": score, "summary": str(got["summary"])[:1500],
                              "bull": [str(x)[:300] for x in (got.get("bull") or [])][:4],
                              "bear": [str(x)[:300] for x in (got.get("bear") or [])][:4],
                              "watch": [str(x)[:300] for x in (got.get("watch") or [])][:4],
                              "updatedAt": iso(now), "source": "model"}
        changed = True
    return changed


def safe(fn, *args, default=None):
    try:
        return fn(*args)
    except Exception as exc:  # one broken source must not stop the scan
        print(f"[warn] {fn.__name__}{args}: {exc}")
        return default


# ---- core logic ------------------------------------------------------------
def queries_for(stock, full, extra):
    """Search phrases for one stock. The first is used every run; the rest every third run."""
    base = list(stock.get("queries", []))
    if stock["id"] == "macro":
        return base if full else base[:2]
    leaders = list(stock.get("leaders", []))
    generic = [f"{stock.get('nameEn') or stock['name']} CEO", f"מנכ\"ל {stock['name']}"]
    qs = base[:1] + (base[1:] + leaders + generic if full else []) + list(extra)
    seen, out = set(), []
    for q in qs:
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out


def collect_events(stock, known_ids, now, full=True, extra=()):
    """New headlines for one stock (or the macro pseudo-stock), classified."""
    is_macro = stock["id"] == "macro"
    rules = MACRO_RULES if is_macro else COMPANY_RULES
    match = [m.lower() for m in stock.get("match", []) + stock.get("leaders", [])]
    # headlines usually name a leader by surname only; short surnames would match unrelated words
    match += [n.split()[-1].lower() for n in stock.get("leaders", []) if len(n.split()[-1]) >= 5]
    new = []
    for q in queries_for(stock, full, extra):
        lang = "he" if re.search(r"[֐-׿]", q) else "en"
        for item in safe(fetch_news, q, lang, default=[]) or []:
            title = item["title"]
            if not title or (now - item["at"]) > timedelta(days=3):
                continue
            if match and not any(m in title.lower() for m in match):
                continue
            rule = match_rule(title, rules)
            eid = hashlib.sha1((stock["id"] + re.sub(r"\W+", "", title.lower())[:60]).encode()).hexdigest()[:16]
            if eid in known_ids:
                continue
            known_ids.add(eid)
            quality = source_quality(item["source"])
            weight = rule["weight"] if rule else 1
            direction = 0 if is_macro or not rule else rule["dir"]
            label = rule["label"] if rule else ""
            low = title.lower()
            if rule and AMOUNT_RE.search(title):          # a deal measured in billions is more material
                weight = min(5, weight + 1)
            if rule and not is_macro and any(n in low for n in NEGATIONS):
                direction, weight = 0, max(1, weight - 1)  # "denies / cancels / not": direction unclear
                label += " (ניסוח שלילי, כיוון לא ברור)"
            new.append({
                "id": eid, "stockId": stock["id"], "at": iso(item["at"]),
                "type": "macro" if is_macro else (rule["type"] if rule and rule["type"] in ("analyst", "statement") else "news"),
                "q": q,
                "rule": rule["type"] if rule else "other", "label": label, "classifiedBy": "rules",
                "norule": rule is None,
                "title": title, "summary": ("סווג לפי מילות מפתח: " + label + ".") if rule else "",
                "impact": impact_word(direction), "dir": direction, "weight": weight, "quality": quality,
                "important": bool(rule) and weight >= 4 and quality >= 0.6 and not (rule["type"] == "statement" and direction == 0),
                "source": item["source"], "url": item["url"] if item["url"].startswith("https://") else "",
            })
    return new


def learned_mult(weights, kind):
    """How much a signal type counts, from its own track record (1.0 until there is enough of one)."""
    w = (weights or {}).get(kind) or {}
    n = w.get("n", 0)
    if n < MIN_SAMPLES:
        return 1.0
    return max(0.5, min(1.4, 0.4 + 1.2 * w.get("ok", 0) / n))


def score_stock(stock, events, change_pct, momentum_pct, sentiment, now, weights=None, params=None):
    """Weighted, time-decayed sum of signals. Returns (score, reasons, dominant signal type)."""
    P = params or PARAMS
    parts = []
    for e in events:
        if e["stockId"] == stock["id"]:
            d = e.get("dir", 0)
        elif e["stockId"] == "macro":
            if "effects" in e:      # set by the model
                d = e["effects"].get(stock.get("category"), 0)
            else:
                rule = next((r for r in MACRO_RULES if r["label"] == e.get("label")), None)
                d = rule["effect"].get(stock.get("category"), 0) if rule else 0
        else:
            continue
        if not d:
            continue
        age = (now - parse_iso(e["at"])).total_seconds() / 86400
        if age > 10 or age < 0:
            continue
        kind = e.get("rule") or "other"
        val = (d * e.get("weight", 1) * e.get("quality", DEFAULT_QUALITY) * 0.5 ** (age / P["half_life"])
               * learned_mult(weights, kind))
        parts.append((val, e.get("label") or e["title"][:40], kind))
    parts.sort(key=lambda p: -abs(p[0]))
    # Ten outlets reporting one story are one signal, not ten: within each signal type and direction
    # the strongest headline counts in full, the second at 30%, the third at 10%, the rest not at all.
    score, seen_kind, shown = 0.0, {}, []
    for v, label, kind in parts:
        key = (kind, v > 0)
        rank = seen_kind.get(key, 0)
        seen_kind[key] = rank + 1
        score += v * (1.0, 0.3, 0.1)[rank] if rank < 3 else 0.0
        if rank == 0:
            shown.append((v, label))
    dominant = parts[0][2] if parts else "momentum"
    reasons = [f"{label} ({'+' if v > 0 else '−'})" for v, label in shown[:3]]
    if momentum_pct is not None:
        m = max(-1.0, min(1.0, momentum_pct / 5.0)) * P["momentum"] * learned_mult(weights, "momentum")
        score += m
        reasons.append(f"מומנטום 5 ימים {momentum_pct:+.1f}%")
    if sentiment is not None:
        s = sentiment[0]
        if abs(s) >= 80:      # extreme crowd mood is treated as a warning, not a signal
            score -= 0.4 if s > 0 else -0.4
            reasons.append("סנטימנט קיצוני ברשת, נלקח כאזהרה")
        else:
            score += s / 100 * 0.5
    # what is already in the price: a big move today in the score's direction uses up the edge
    if change_pct is not None and abs(change_pct) >= BIG_MOVE_PCT and (change_pct > 0) == (score > 0):
        score *= P["priced_in"]
        if P["priced_in"] < 1:
            reasons.append("חלק מהחדשות כבר מגולם במחיר")
    return score, reasons, dominant


def make_forecast(score, reasons, accuracy, now, cap=None):
    thr = PARAMS["threshold"]
    direction = "up" if score > thr else "down" if score < -thr else "flat"
    conf = 35 + min(35, abs(score) * 7) if direction != "flat" else 40
    if accuracy is not None and accuracy < 0.5:
        conf = min(conf, 45)   # the track record is poor, so do not sound sure
    if cap:
        conf = min(conf, cap)  # high-confidence calls have not been earning their confidence
    if not llm_ready():
        conf = min(conf, 55)   # headlines were sorted by keywords only, so do not sound sure
    text = "אותות: " + ", ".join(reasons) + "." if reasons else "אין אותות מספיק חזקים לכיוון כלשהו."
    return {"dir": direction, "confidence": round(conf), "reason": text, "at": iso(now), "score": round(score, 2)}


def resolve_forecasts(forecasts, prices, now, weights, bars=None):
    """Judge each open forecast against the close of the first session after it was made, once that
    session has ended, and learn from the result."""
    for f in forecasts:
        if f.get("outcome") or f["stockId"] not in prices:
            continue
        closes = (bars or {}).get(f["stockId"])
        if closes and f.get("barDate"):
            later = [(t, c) for t, c in closes if t.date().isoformat() > f["barDate"]]
            if not later:
                continue
            start, price = later[0]
            if len(later) == 1 and (now - start) < timedelta(hours=20):
                continue                     # that session is still trading: its price is not a close yet
        else:                                # records made before barDate existed
            price, last_bar = prices[f["stockId"]]
            made = parse_iso(f["at"])
            if (now - made) < timedelta(hours=20) or last_bar.date() <= made.date():
                continue
        chg = (price / f["priceAt"] - 1) * 100
        ok = chg > 0.5 if f["dir"] == "up" else chg < -0.5 if f["dir"] == "down" else abs(chg) <= 1.5
        f.update(outcome="correct" if ok else "wrong", priceAfter=round(price, 2), resolvedAt=iso(now))
        if f["dir"] != "flat":   # a "no clear direction" call teaches nothing about a signal
            w = weights.setdefault(f.get("signal") or "other", {"n": 0, "ok": 0})
            w["n"] += 1
            w["ok"] += int(ok)


def accuracy_for(forecasts, stock_id):
    done = [f for f in forecasts if f["stockId"] == stock_id and f.get("outcome") and f["dir"] != "flat"]
    return sum(f["outcome"] == "correct" for f in done) / len(done) if len(done) >= 10 else None


def add_lesson(lessons, lid, now, title, what, fix, stock_id=None):
    """Lessons are written by the scanner itself whenever it changes how it works."""
    if any(x["id"] == lid for x in lessons):
        return
    item = {"id": lid, "at": iso(now), "title": title, "what": what, "fix": fix, "auto": True}
    if stock_id:
        item["stockId"] = stock_id
    lessons.insert(0, item)


def backtest(params, hist, events, weights):
    """Replay the last weeks: what would these settings have forecast each day, and was it right?
    Returns (directional calls, correct calls, stock-days examined)."""
    calls = hits = days = 0
    for st, closes in hist:
        closes = closes[-(TUNE_DAYS + 7):]
        mine = [e for e in events if e["stockId"] in (st["id"], "macro")]
        for i in range(6, len(closes) - 1):
            day, price = closes[i]
            asof = day + timedelta(hours=22)                      # after that day's close
            known = [e for e in mine if parse_iso(e["at"]) <= asof]
            change = (price / closes[i - 1][1] - 1) * 100
            momentum = (price / closes[i - 5][1] - 1) * 100
            score, _, _ = score_stock(st, known, change, momentum, None, asof, weights, params)
            days += 1
            if abs(score) <= params["threshold"]:
                continue
            nxt = (closes[i + 1][1] / price - 1) * 100
            calls += 1
            hits += (nxt > 0.5) if score > 0 else (nxt < -0.5)
    return calls, hits, days


def tune(params, hist, events, weights, lessons, now):
    """Once a day: try changing one setting at a time and keep the change only if the replay
    shows clearly better forecasts on enough cases. Returns (params, summary for the site)."""
    calls, hits, days = backtest(params, hist, events, weights)
    acc = hits / calls if calls else 0.0
    best = None
    for key, values in PARAM_GRID.items():
        for v in values:
            if v == params[key]:
                continue
            cand = dict(params, **{key: v})
            c, h, _ = backtest(cand, hist, events, weights)
            if c < TUNE_MIN_CALLS or c < 0.08 * days:
                continue                      # too few calls to trust, or a setting that almost never commits
            a = h / c
            if a >= max(acc + TUNE_MARGIN, 0.5) and (best is None or a > best[3]):
                best = (key, v, c, a, cand)
    info = {"calls": calls, "hits": hits, "days": days, "acc": round(acc * 100) if calls else None}
    if best:
        key, v, c, a, cand = best
        add_lesson(lessons, f"l-tune-{now.astimezone(IL).date().isoformat()}", now,
                   "הגדרות התחזית עודכנו אוטומטית",
                   f"בבדיקה לאחור על {days} ימי מסחר של המניות ברשימה, ההגדרות הקודמות פגעו ב-{round(acc * 100)}% "
                   f"מתוך {calls} תחזיות כיוון.",
                   f"{PARAM_HE[key]}: {params[key]:g} ← {v:g}. באותה בדיקה ההגדרה החדשה פגעה ב-{round(a * 100)}% "
                   f"מתוך {c} תחזיות.")
        info = {"calls": c, "hits": round(a * c), "days": days, "acc": round(a * 100)}
        params = cand
    return params, info


def weight_lessons(weights, lessons, now):
    """Write a lesson when a signal type earns a lower or higher weight from its own record."""
    for kind, w in weights.items():
        if w.get("n", 0) < MIN_SAMPLES:
            continue
        m = learned_mult(weights, kind)
        band = "low" if m < 0.8 else "high" if m > 1.2 else "mid"
        if band != w.get("band"):
            if band != "mid":
                label = TYPE_LABELS.get(kind, "מומנטום" if kind == "momentum" else kind)
                add_lesson(lessons, f"l-weight-{kind}-{band}-{w['n']}", now,
                           f"האות \"{label}\" מקבל משקל {'נמוך' if band == 'low' else 'גבוה'} יותר",
                           f"תחזיות שהוכרעו על ידי האות הזה פגעו {w['ok']} פעמים מתוך {w['n']}.",
                           f"האות נספר עכשיו פי {m:.2f} בחישוב הציון.")
            w["band"] = band


def calibrate(forecasts, model, lessons, now):
    """If confident calls are right less often than hesitant ones, stop sounding confident."""
    done = [f for f in forecasts if f.get("outcome") and f["dir"] != "flat"]
    hi = [f for f in done if f.get("confidence", 0) >= 55]
    lo = [f for f in done if f.get("confidence", 0) < 55]
    if len(hi) < 10 or len(lo) < 5:
        return model.get("confCap")
    a_hi = sum(f["outcome"] == "correct" for f in hi) / len(hi)
    a_lo = sum(f["outcome"] == "correct" for f in lo) / len(lo)
    if a_hi < a_lo and not model.get("confCap"):
        model["confCap"] = 55
        add_lesson(lessons, f"l-conf-cap-{len(hi)}", now, "רמת הביטחון הוגבלה ל-55%",
                   f"תחזיות בביטחון גבוה פגעו ב-{round(a_hi * 100)}% ({len(hi)} תחזיות), פחות מתחזיות בביטחון נמוך "
                   f"({round(a_lo * 100)}%, {len(lo)} תחזיות).",
                   "עד שהיחס יתהפך, אף תחזית לא מוצגת בביטחון של מעל 55%.")
    elif a_hi >= a_lo + 0.05 and model.get("confCap"):
        model["confCap"] = None
        add_lesson(lessons, f"l-conf-free-{len(hi)}", now, "הוסרה ההגבלה על רמת הביטחון",
                   f"תחזיות בביטחון גבוה חזרו לפגוע יותר ({round(a_hi * 100)}% מול {round(a_lo * 100)}%).",
                   "רמת הביטחון שוב נקבעת לפי עוצמת האותות.")
    return model.get("confCap")


SEED_LESSONS = [{
    "id": "l-2026-12-07-leader-statement", "at": "2026-12-07T12:00:00Z", "stockId": "ant",
    "title": "הצהרה פומבית של מנכ\"ל הזיזה את המניה והתפספסה",
    "what": "מנכ\"ל Anthropic פרסם ב-X תמיכה בהשהיה עולמית מותנית של פיתוח AI, המניה ירדה בכ-6%, והבוט לא דיווח על כך.",
    "fix": "בכל סריקה מחפשים הצהרות של מנכ\"ל, מייסדים ובעלי שליטה (פוסטים, ראיונות, עדויות), והן מסווגות כסוג אירוע נפרד שמקפיץ התראה.",
}]


def handle_commands(watch, state):
    """Add or remove stocks from Telegram: /add <name>, /remove <name>, /list. Returns True if the list changed."""
    changed = False
    for uid, text in safe(fetch_commands, state.get("tgOffset", 0), default=[]) or []:
        state["tgOffset"] = max(state.get("tgOffset", 0), uid)
        if TG["claimed"]:
            TG["claimed"] = False
            safe(send_telegram, "מחובר ✅ מעכשיו ההתראות של מעקב מניות יגיעו לכאן.\n"
                                "פקודות: /list, /add <שם חברה>, /remove <שם>")
        cmd, _, arg = text.partition(" ")
        cmd, arg = cmd.lower().split("@")[0], arg.strip()
        stocks = watch["stocks"]
        if cmd == "/list":
            safe(send_telegram, "במעקב: " + ", ".join(s["name"] for s in stocks))
        elif cmd == "/remove" and arg:
            hit = [s for s in stocks if arg.lower() in (s["name"].lower(), s["id"], s.get("display", "").lower(),
                                                        (s.get("nameEn") or "").lower())]
            if hit:
                watch["stocks"] = [s for s in stocks if s is not hit[0]]
                changed = True
                safe(send_telegram, f"{hit[0]['name']} הוסרה מהמעקב.")
            else:
                safe(send_telegram, f"לא מצאתי את \"{arg}\" ברשימה. /list מציג את השמות.")
        elif cmd == "/add" and arg:
            found = safe(fetch_symbol, arg)
            sym = found["symbol"] if found else ""
            sid = re.sub(r"[^a-z0-9]+", "-", (sym or arg).lower()).strip("-") or hashlib.sha1(arg.encode()).hexdigest()[:8]
            if any(s["id"] == sid for s in stocks):
                safe(send_telegram, f"{arg} כבר במעקב.")
                continue
            name_en = found["name"] if found else arg
            info = ask_model(CLASSIFY_MODELS, 'Return only JSON: {"category": one of banks, ai, defense, tech, chips, '
                             'aviation, other; "leaders": [full names of the current CEO and founder, at most 2, or []]}',
                             f"Company: {name_en} ({sym})", max_tokens=200) or {}
            entry = {"id": sid, "name": arg, "nameEn": name_en,
                     "category": info.get("category") if info.get("category") in CATEGORIES else "other",
                     "leaders": [str(x) for x in (info.get("leaders") or [])][:2],
                     "queries": list(dict.fromkeys([arg, name_en])), "match": list(dict.fromkeys([arg.lower(), name_en.lower()]))}
            if found:
                entry.update(ticker=sym, display=sym.split(".")[0], exchange=found["exchange"], status="traded",
                             currency="ILS" if sym.endswith(".TA") else "USD")
                if "." not in sym:
                    entry["stocktwits"] = sym
            else:
                entry.update(status="private", statusNote="לא נמצא סימול מסחר. מעקב חדשות בלבד.")
            stocks.append(entry)
            changed = True
            safe(send_telegram, f"{arg} נוספה למעקב" + (f" ({sym})." if found else ", בלי מחיר: לא נמצא סימול."))
    return changed


def run(now=None):
    now = now or datetime.now(timezone.utc)
    watch = load_json(WATCH, {"stocks": []})
    state = load_json(DATA, {})
    state.update(load_json(STATE, {}))       # bookkeeping lives in its own file (older runs kept it in data.json)
    analysis = load_json(ANALYSIS, {})
    TG["chat"], TG["claimed"] = state.get("tgChat"), False
    if handle_commands(watch, state):
        WATCH.write_text(json.dumps(watch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    events = state.get("updates", [])
    # stored headlines must still pass today's rules (the rules get stricter over time)
    events = [e for e in events if e.get("classifiedBy") != "rules"
              or (e["stockId"] == "macro" and match_rule(e["title"], MACRO_RULES))
              or (e["stockId"] != "macro" and (e.get("rule") != "other" or e.get("quality", 0) >= 0.9))]
    forecasts = state.get("forecasts", [])
    weights = state.get("weights", {})
    lessons = state.get("lessons") or [dict(x) for x in SEED_LESSONS]
    unexplained = state.get("unexplained", [])
    learned = state.get("learnedQueries", {})
    model = state.get("model", {})
    PARAMS.clear()
    PARAMS.update(DEFAULT_PARAMS)
    PARAMS.update({k: v for k, v in (model.get("params") or {}).items() if k in DEFAULT_PARAMS})
    conf_cap = model.get("confCap")
    hist = []
    prev = {s["id"]: s for s in state.get("stocks", [])}
    alerted = state.get("alerted", {})
    seen = state.get("seen", [])
    known = {e["id"] for e in events} | set(seen)
    today_il = now.astimezone(IL).date().isoformat()
    hour_il = now.astimezone(IL).hour
    BUDGET["used"] = (state.get("modelCalls") or {}).get(today_il, 0)
    LLM.clear()
    if (state.get("llm") or {}).get("day") == today_il:
        LLM.update({k: v for k, v in state["llm"].items() if k != "day"})
    full = (now.minute // 10) % 3 == 0          # the wider set of searches runs every third scan
    alerts, new_events, stocks_out, prices = [], [], [], {}
    first_run = not state.get("seen")

    open_moves = {u["stockId"]: u for u in unexplained
                  if not u.get("explainedBy") and (now - parse_iso(u["at"])) < timedelta(hours=48)}
    new_events += collect_events(dict(watch.get("macro", {}), id="macro"), known, now, full)
    for st in watch["stocks"]:
        extra = list(learned.get(st["id"], []))
        mv = open_moves.get(st["id"])
        if mv:   # still looking for the reason behind a sharp move: search harder for this stock
            en, word = st.get("nameEn") or st["name"], "falls" if mv["changePct"] < 0 else "jumps"
            extra += [f"{en} stock {word}", f"{en} shares why", f"מניית {st['name']}"]
        new_events += collect_events(st, known, now, full or bool(mv), extra)
    seen = (seen + [e["id"] for e in new_events])[-4000:]   # remember rejected headlines too
    stocks_by_id = {s["id"]: s for s in watch["stocks"]}
    new_events = refine_with_model(new_events, stocks_by_id)
    events = sorted(events + new_events, key=lambda e: e["at"], reverse=True)[:MAX_EVENTS]
    names = {s["id"]: s["name"] for s in watch["stocks"]}

    # a reason found late for a sharp move becomes a lesson, and the search that found it becomes permanent
    for e in new_events:
        mv = open_moves.get(e["stockId"])
        if mv and e.get("weight", 1) >= 3 and not mv.get("explainedBy"):
            mv["explainedBy"] = e["title"]
            hours = round((now - parse_iso(mv["at"])).total_seconds() / 3600)
            st = stocks_by_id[e["stockId"]]
            if e.get("q") and e["q"] not in st.get("queries", []) and e["q"] not in learned.get(st["id"], []):
                learned[st["id"]] = (learned.get(st["id"], []) + [e["q"]])[-3:]
            lessons.insert(0, {"id": "l-" + mv["id"], "at": iso(now), "stockId": st["id"],
                               "title": f"תנועה של {mv['changePct']:+.1f}% שהוסברה באיחור של כ-{hours} שעות",
                               "what": f"הסיבה שנמצאה: {e['title']}",
                               "fix": f"החיפוש \"{e.get('q', '')}\" נוסף לסריקה הקבועה של המניה.", "auto": True})

    for st in watch["stocks"]:
        out = {k: st[k] for k in ("id", "name", "category", "status") if k in st}
        out.update(nameEn=st.get("nameEn", ""), ticker=st.get("display", ""), exchange=st.get("exchange", ""),
                   currency=st.get("currency", ""), statusNote=st.get("statusNote", ""), updatedAt=iso(now))
        change = momentum = sentiment = None
        if st.get("status") == "traded" and st.get("ticker"):
            got = safe(fetch_prices, st["ticker"])
            if got and len(got[0]) >= 2:
                closes, cur = got[0], got[1]
                intraday = got[2] if len(got) > 2 else []
                div = 100.0 if (cur in ("ILA", "ILa") or (cur is None and st["ticker"].endswith(".TA"))) else 1.0
                closes = [(aware(t), c / div) for t, c in closes]
                intraday = [(aware(t), c) for t, c in intraday]
                price = closes[-1][1]
                change = (price / closes[-2][1] - 1) * 100
                if len(closes) >= 6:
                    momentum = (price / closes[-6][1] - 1) * 100
                out.update(price=round(price, 2), changePct=round(change, 2),
                           history=[{"t": iso(t), "p": round(c, 2)} for t, c in closes])
                if intraday:
                    out["intraday"] = [{"t": iso(t), "p": round(c / div, 2)} for t, c in intraday[-140:]]
                    out["priceAt"] = iso(intraday[-1][0])
                prices[st["id"]] = (price, closes[-1][0])
                hist.append((st, closes))
            elif st["id"] in prev:   # price source failed: keep the last known numbers
                for k in ("price", "changePct", "history", "intraday", "priceAt"):
                    if k in prev[st["id"]]:
                        out[k] = prev[st["id"]][k]
            if st.get("stocktwits") and full:
                sentiment = safe(fetch_sentiment, st["stocktwits"])
                if sentiment:
                    out["sentiment"] = {"score": sentiment[0],
                                        "note": f"לפי {sentiment[1]} הודעות מתויגות ב-Stocktwits."}
            elif "sentiment" in prev.get(st["id"], {}):
                out["sentiment"] = prev[st["id"]]["sentiment"]
            score, reasons, dominant = score_stock(st, events, change, momentum, sentiment, now, weights)
            acc_st = accuracy_for(forecasts, st["id"])
            if acc_st is not None and acc_st < 0.5:
                add_lesson(lessons, f"l-stock-cap-{st['id']}", now, f"הביטחון בתחזיות על {st['name']} הוגבל",
                           f"פחות ממחצית מתחזיות הכיוון על המניה פגעו ({round(acc_st * 100)}%).",
                           "עד שהרקורד ישתפר, תחזיות על המניה הזאת מוצגות בביטחון של 45% לכל היותר.", st["id"])
            fc = make_forecast(score, reasons, acc_st, now, conf_cap)
            out["forecast"] = fc
            old_dir = (prev.get(st["id"], {}).get("forecast") or {}).get("dir")
            if old_dir in ("up", "down") and fc["dir"] in ("up", "down") and old_dir != fc["dir"]:
                alerts.append(f"{st['name']}: התחזית התהפכה, עכשיו {DIR_HE[fc['dir']]} ({fc['confidence']}%). {fc['reason']}")
            fid = f"{st['id']}-{today_il}"
            weekday = now.astimezone(IL).weekday() < 5
            if (st["id"] in prices and weekday and hour_il >= FORECAST_HOUR
                    and not any(f["id"] == fid for f in forecasts)):
                forecasts.append({"id": fid, "stockId": st["id"], "at": iso(now), "dir": fc["dir"],
                                  "confidence": fc["confidence"], "priceAt": round(prices[st["id"]][0], 2),
                                  "horizonDays": 1, "outcome": None, "signal": dominant,
                                  "barDate": prices[st["id"]][1].date().isoformat()})
            if change is not None and abs(change) >= BIG_MOVE_PCT and alerted.get(st["id"]) != today_il:
                alerted[st["id"]] = today_il
                alerts.append(f"{st['name']}: תנועה חריגה היום, {change:+.1f}%.")
            # a sharp move nobody explained: say so, and keep digging in the next scans
            mid = f"{st['id']}-{today_il}"
            if change is not None and abs(change) >= UNEXPLAINED_PCT and not any(u["id"] == mid for u in unexplained):
                reason = any(e["stockId"] == st["id"] and e.get("weight", 1) >= 3
                             and (now - parse_iso(e["at"])) < timedelta(hours=36) for e in events)
                if not reason:
                    unexplained.append({"id": mid, "stockId": st["id"], "at": iso(now), "changePct": round(change, 2)})
                    alerts.append(f"{st['name']}: זזה {change:+.1f}% ולא נמצאה סיבה בחדשות. ממשיך לחפש בסריקות הבאות.")
        stocks_out.append(out)

    resolve_forecasts(forecasts, prices, now, weights, {st["id"]: closes for st, closes in hist})
    weight_lessons(weights, lessons, now)
    model["confCap"] = calibrate(forecasts, model, lessons, now)
    if model.get("tunedOn") != today_il and hour_il >= 6 and hist:   # once a day, replay and adjust
        new_params, info = tune(dict(PARAMS), hist, events, weights, lessons, now)
        model.update(params=new_params, backtest=info, tunedOn=today_il, tunedAt=iso(now))
    model.setdefault("params", dict(PARAMS))
    forecasts = sorted(forecasts, key=lambda f: f["at"], reverse=True)[:MAX_FORECASTS]

    # full written analysis per company, refreshed once a day (or supplied by Claude in analysis.json)
    if daily_thesis(watch["stocks"], stocks_out, events, forecasts, analysis, now):
        ANALYSIS.write_text(json.dumps(analysis, ensure_ascii=False, indent=1), encoding="utf-8")
    for out in stocks_out:
        if out["id"] in analysis:
            out["thesis"] = analysis[out["id"]]

    for e in new_events:
        if e["important"]:
            who = names.get(e["stockId"], "מאקרו")
            lean = {"up": "נוטה לעלייה", "down": "נוטה לירידה", "flat": "כיוון לא ברור"}[e["impact"]]
            why = f"\n{e['summary']}" if e.get("classifiedBy") == "model" and e.get("summary") else ""
            alerts.append(f"{who}: {e['title']} ({e['label']}, {lean}){why}\n{e['url']}")

    digest_key = f"{today_il}-{hour_il}"
    message = None
    if first_run:
        message = f"מעקב המניות הופעל: {len(stocks_out)} מניות במעקב. מעכשיו יגיעו לכאן התראות וסיכומים."
    elif alerts:
        message = "\n\n".join(alerts[:8])
    elif hour_il in DIGEST_HOURS and state.get("lastDigest") != digest_key:
        lines = [f"{s['name']}: {DIR_HE[s['forecast']['dir']]} ({s['forecast']['confidence']}%)"
                 + (f", {s['changePct']:+.1f}% היום" if "changePct" in s else "")
                 for s in stocks_out if "forecast" in s]
        since = [e for e in events if (now - parse_iso(e["at"])) < timedelta(hours=5)]
        message = "סיכום מעקב מניות\n" + "\n".join(lines) + f"\nכותרות חדשות ב-5 השעות האחרונות: {len(since)}"
    if hour_il in DIGEST_HOURS:
        state["lastDigest"] = digest_key
    sent = bool(message) and (safe(send_telegram, message, default=False) or False)

    prov = llm_provider()
    model["reader"] = {"name": prov["name"] if prov else None, "callsToday": BUDGET["used"],
                       "byModel": sum(e.get("classifiedBy") == "model" for e in events)}
    public = {"meta": {"lastRun": iso(now), "newEvents": len(new_events), "alertSent": sent},
              "stocks": stocks_out, "updates": events, "forecasts": forecasts, "weights": weights, "model": model,
              "lessons": lessons[:40]}
    private = {"unexplained": unexplained[-60:], "learnedQueries": learned, "alerted": alerted,
               "lastDigest": state.get("lastDigest"), "seen": seen, "tgOffset": state.get("tgOffset", 0),
               "tgChat": TG["chat"],
               "modelCalls": {today_il: BUDGET["used"]}, "llm": dict(LLM, day=today_il)}
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(public, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    STATE.write_text(json.dumps(private, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    result = dict(public, **private)
    print(f"stocks={len(stocks_out)} new_events={len(new_events)} alerts={len(alerts)} telegram_sent={sent} "
          f"model_calls_today={BUDGET['used']}")
    return result, message


if __name__ == "__main__":
    run()
