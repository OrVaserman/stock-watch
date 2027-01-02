#!/usr/bin/env python3
"""Hourly stock-watch scanner. Runs free on GitHub Actions, no AI model involved.

Collects prices, headlines and crowd sentiment for the stocks in watchlist.json,
classifies each headline with keyword rules, combines the signals into a score
with time decay, writes docs/data.json for the site, and sends Telegram alerts.
"""
import functools
import hashlib
import html
import json
import math
import os
import random
import re
import time
import warnings
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import requests

import ahead as dates_ahead
import amend
import checkup
import dividends
import hebrew
import home
import model as fmodel
import net
import nowcast
import paper
import proof
import research
import sources

# yfinance prints this on every quote (2,730 lines a day), which buries the warnings that matter. Its version
# is pinned in requirements.txt, so the day fast_info goes away is a day we choose.
warnings.filterwarnings("ignore", message=".*fast_info.*")
import notify
import outside
import preopen
import ranges
import tuesday
import war
import webpush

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
TUNE_ENABLED = False
TUNE_DAYS = 45            # trading days replayed
TUNE_MIN_CALLS = 40       # directional calls a setting must make in the replay to be trusted
TUNE_MARGIN = 0.05        # a new setting must beat the current one by this much
BIG_MOVE_PCT = 4.0        # a day's move this large, in the news's direction, has the news in it already (score_stock);
                          # which moves are alerted is decided by each stock's own usual day (notify.is_sharp)
MAX_EVENTS = 900          # ceiling on the news items kept in memory (see retain_events)
KEEP_NEWEST = 40          # per stock: its newest items stay whatever they are
KEEP_PER_STOCK = 90       # per stock in all: beyond the newest, the items that still weigh on its score
KEEP_RANG = 5             # days that a headline stays on the page after it rang, whatever else its company has (still_shown)
KEEP_DAYS = 12            # an item with a days-long effect is forgotten by the score after ten days
KEEP_DAYS_LONG = 30       # a weighty item whose effect lasts weeks or months
SEEN_KEEP = 8000          # headline ids remembered, so a headline is not taken twice (headlines are read up to 3 days back)
MAX_FORECASTS = 1500      # calls kept: 28 a trading day, so about ten weeks. At 600 the record the calibration learns from would have begun to shrink on Jan 11 2027
DIGEST_HOURS = (9, 13, 17, 22)   # Israel time
FORECAST_HOUR = 9         # Israel time: the day's recorded forecast is made at the first run after this hour
MODEL_DAILY_CAP = 184     # answered calls a day, over all models. On Dec 24 to 30, 2026 they answered 193 to 223 with no refusal. Each has a free allowance of its own, which is not
                          # published here: "modelUse" in the state counts what each one answered and refused, and
                          # "modelLimits" keeps the limit a refusal named
JUDGE_DAILY = 25          # of them, for the second look at the headlines about to ring (second_look) ...
JUDGE_START = 8           # ... and what of these may be used straight after midnight. Of the 46 scans with an alert from Dec 22 to 23,
                          # 38 had their second look with these numbers; 43 would have with 185, 40 and 12, once it is known that
                          # the free allowance bears them
MEND_DAILY = 6            # of the next line's calls, for correcting broken Hebrew words (mend)
SLIPS_DAILY = 14          # and for reading over the Hebrew of the analyses, two calls for three of them (proof.texts)
MODEL_RESERVE = 40 + SLIPS_DAILY      # kept for the analyses, digests, post-mortems and the nightly review (37 on Dec 22, their
                          # busiest day): headline reading stops short of it, and it is paced through the day so
                          # evening news is read by the model too
SUGGEST_DAILY = 6         # of them, search suggestions: every stock's turn comes in three days, and until Dec 23 all came at once


# How the day's headline-reading calls are spread over the hours in Israel: (from, to, weight). News comes
# mostly while the markets trade. Until Dec 19 the calls were spread evenly and a little ahead, so 38 of the
# 85 were allowed by 07:00 and the last one was gone by 20:50: in the second half of the US session and after
# its close, when results come out, no headline was read by the model at all. On a trading day the reader
# was at its limit in every scan (67 of 67 on Dec 18), so the hours the calls go to decide what gets read.
PACE = ((0, 2, 1.0),      # US after-hours: results and the first reactions to them
        (2, 7, 0.25),     # the quiet hours
        (7, 15, 1.0),     # Tel Aviv's session and the US pre-market
        (15, 24, 1.6))    # the US session and its close
PACE_START = 8            # calls that may be used straight after midnight
BACKFILL_DAILY = 5        # calls a day that old headlines get for themselves, taken in the quiet hours: the pace
BACKFILL_HOURS = (1, 6)   # above leaves them nothing to spare otherwise (Israel time)
# Today's answered calls by the two callers that read headlines: "read" (new and stored ones) and "backfill"
# (old ones). The pace above is the reader's alone. Until Dec 22 it was compared with every call of the day, so
# the morning analyses, the search-term suggestions and the summaries came out of the reader's share while
# the 25 calls kept for them were never used: on Dec 21 the day ended at 83 of 110 calls with 600 headlines
# given up unread, and through Tel Aviv's session the reader got one call an hour.
CALLS = {}
CALLS_KEPT = 5            # the day's last calls are not for reading: the evening summary and the lessons need them
READ_CAP = MODEL_DAILY_CAP - JUDGE_DAILY - MODEL_RESERVE - BACKFILL_DAILY      # the reader's calls in a day, at most


def read_cap():
    """The reader's calls for today: its full share, less whatever the other callers have taken beyond theirs,
    so that the pace still ends at midnight under the day's ceiling instead of running into it in the evening."""
    others = max(0, BUDGET["used"] - CALLS.get("read", 0) - CALLS.get("backfill", 0) - CALLS.get("judge", 0))     # "record" is part of "judge"
    return max(0, min(READ_CAP, MODEL_DAILY_CAP - JUDGE_DAILY - CALLS_KEPT - BACKFILL_DAILY - others))


def day_share(now=None):
    """The part of the day's news that has come by this hour, by PACE: 0 at midnight in Israel, 1 at the next."""
    t = (now or datetime.now(timezone.utc)).astimezone(IL)
    h = t.hour + t.minute / 60
    return sum((min(h, b) - a) * w for a, b, w in PACE if h > a) / sum((b - a) * w for a, b, w in PACE)


def classify_allowance(now=None):
    """How many headline-reading calls may have been used by this time of day."""
    cap = read_cap()
    return min(cap, PACE_START + int(max(0, cap - PACE_START) * day_share(now)))


MIN_SAMPLES = 8           # forecasts of one signal type needed before its weight is adjusted
RULE_BASES = ("base", "filing", "memory", "newyork", "outside")     # calls made by a measured rule, not by reading the news
# The daily call from New York's trading outside regular hours (model.outside_study). On since Dec 24, after the prices the
# scans had seen on two days were compared with the history it was graded on: the evening's last price was the same for
# all seven stocks on both, the close it is measured from differed by 0.00 to 0.24 percent, and the index future by up
# to 0.05 points of a percent at every hour looked at. False switches it off.
OUT_LIVE = True
PRICE_BASES = ("newyork", "outside")     # ... of these, from a price outside this market's hours: what the bot would have said without it is kept beside the call

# Language model for reading headlines and writing the daily analysis. Any provider with an
# OpenAI-compatible endpoint works; the first one whose key is set as a repository secret is used.
# Without a key, or when the call fails, the keyword rules below take over.
LLM_PROVIDERS = [
    {"env": "GEMINI_API_KEY", "name": "Gemini", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
     "fast": ["flash-lite", "flash", "gemma-3-27b"], "strong": ["flash", "flash-lite", "gemma-3-27b"]},
    {"env": "GROQ_API_KEY", "name": "Groq", "base": "https://api.groq.com/openai/v1",
     "fast": ["instant", "8b", "llama"], "strong": ["versatile", "70b", "llama"]},
    {"env": "LLM_API_KEY", "name": "custom", "base": os.environ.get("LLM_BASE_URL", ""), "fast": [""], "strong": [""]},
]
LLM_SKIP = ("embed", "tts", "image", "audio", "live", "vision", "guard", "whisper", "aqa", "veo", "imagen",
            "robotics", "computer", "speech", "translate", "learnlm", "omni", "decision")
LLM = {}                     # provider and model names chosen for this run (kept in state.json for the day)
# used when the provider's model list cannot be read; "-latest" names follow the provider's current model
# Gemma has a much larger free daily allowance than Flash, so it is the fallback when Flash runs out
DEFAULT_MODELS = {"Gemini": {"fast": ["gemini-flash-lite-latest", "gemini-flash-latest", "gemma-3-27b-it"],
                             "strong": ["gemini-flash-latest", "gemini-flash-lite-latest", "gemma-3-27b-it"]},
                  "Groq": {"fast": ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"],
                           "strong": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]}}
TRANSLATE_PER_RUN = 40       # headlines translated per scan by the free translation service when no model did it
CLASSIFY_MODELS, THESIS_MODELS = "fast", "strong"
CLASSIFY_BATCH = 16          # headlines per model call (each now carries a translation and an explanation)
CLASSIFY_MAX_CALLS = 3       # per run
REPEATS_A_CALL = 4           # of them, headlines that repeat a story already read, at most: a second opinion on it. More calls
                             # are for new stories; repeats bring repeated alerts
READ_FEW, READ_SOON_MIN = 8, 10      # a call is worth making for so many new stories, or for one that has waited so long
THESIS_MAX_PER_RUN = 3
MODEL_SECONDS = 150          # model time allowed per scan, so a slow or busy model never delays prices and alerts
CLOCK = {"start": 0.0, "model": 0.0}      # when the scan began, and the seconds of it spent waiting for the model
THESIS_V = 4                 # the rules that write an analysis. After a change of them each is written again the next morning, as every day
THESIS_REDO = {"nxsn", "eslt", "aryt", "bsen", "iai", "rafael"}      # ... and the same day where they said what is not so: two rounds with Iran of five, or a demand that no headline told (Jan 2 2027)
THESIS_NEW_DAYS, THESIS_OLD_DAYS = 14, 135      # a company's news and its earlier news, in days
CLAUDE_THESIS_DAYS = 3       # a thesis written by Claude is kept this long before the free model may replace it
CATEGORIES = ("banks", "ai", "defense", "tech", "chips", "aviation", "other")
SECTOR_OF = {"tech": "ai", "chips": "ai"}        # stocks that move together, whatever their label: AMD, Nvidia, Anthropic
# why each kind of news matters, for headlines that no language model explained
WHY_HE = {
    "earnings": "דוחות מראים אם העסק באמת גדל. השוק מגיב בעיקר לפער מול הציפיות ולתחזית להמשך, פחות למספר עצמו.",
    "deal": "רכישה או מיזוג משנים את גודל החברה ואת הכיוון שלה. לקונה ההשפעה תלויה במחיר ובמימון; לנרכשת היא בדרך כלל חיובית.",
    "contract": "חוזה או הזמנה מוסיפים הכנסות עתידיות. ההשפעה תלויה בגודל ההזמנה ביחס להכנסות השנתיות של החברה.",
    "legal": "תביעה, חקירה או רגולציה יוצרות סיכון לקנס, להגבלה על פעילות ולאי ודאות, שהשוק מתמחר מראש.",
    "dilution": "גיוס הון או מכירת מניות מגדילים את כמות המניות ומדללים את בעלי המניות הקיימים, ולפעמים מרמזים על צורך בכסף.",
    "analyst": "שינוי המלצה או מחיר יעד משפיע על קרנות שעוקבות אחרי האנליסטים. ההשפעה לרוב קצרה, לימים בודדים.",
    "management": "שינוי בהנהלה מעלה שאלות על המשך האסטרטגיה. עזיבה פתאומית נתפסת בדרך כלל כשלילית.",
    "ipo": "התקדמות להנפקה קובעת את שווי החברה בשוק ונותנת אפשרות לקנות את המניה. מחיר ההנפקה משפיע גם על חברות דומות.",
    "product": "מוצר חדש או אבן דרך טכנולוגית מחזקים את הסיפור של החברה, אבל ההשפעה על ההכנסות מגיעה בהדרגה.",
    "statement": "דברים של מנכ\"ל, מייסד או בעל שליטה משנים את הציפיות לגבי האסטרטגיה והצמיחה. משקיעים מגיבים מהר להצהרות כאלה.",
    "macro": "החלטות ריבית, אינפלציה ומדיניות משפיעות על כל השוק: על מרווחי הבנקים, על שווי חברות צמיחה ועל העלות של כסף.",
    "geopolitics": "אירוע ביטחוני או מדיני משנה את הסיכון במשק. חברות ביטחוניות יכולות להרוויח, ותעופה בדרך כלל נפגעת.",
    "other": "ידיעה כללית על החברה. בלי פרט מהותי ההשפעה על המחיר בדרך כלל קטנה.",
}
WHY_MACRO = {
    "הורדת ריבית": "ריבית נמוכה מוזילה אשראי ומעלה את השווי של חברות צמיחה, אבל מצמצמת את מרווח הרווח של הבנקים.",
    "העלאת ריבית": "ריבית גבוהה מייקרת אשראי ומורידה את השווי של חברות צמיחה, ובדרך כלל מרחיבה את מרווח הרווח של הבנקים.",
    "הסלמה ביטחונית": "הסלמה מגדילה ביקוש למערכות ביטחוניות ופוגעת בתעופה (ביטולי טיסות). לבנקים ההשפעה לא ברורה מראש.",
    "רגיעה ביטחונית": "רגיעה מורידה את הסיכון במשק: טוב לתעופה ולבנקים, ולפעמים מוריד ציפיות מהחברות הביטחוניות.",
    "מגבלות יצוא שבבים": "הגבלות על מכירת שבבים מתקדמים לסין פוגעות בהכנסות של יצרניות שבבים ושל חברות AI שתלויות בשוק הזה.",
}
NEGATED_HE = "הכותרת מנוסחת בשלילה (הכחשה, ביטול או \"לא\"), ולכן לא ברור לאיזה כיוון היא משפיעה."
SIZE_HE = {1: "קטנה (פחות מ-1%)", 2: "בינונית (1%–3%)", 3: "גדולה (מעל 3%)"}
HORIZON_HE = {"days": "בימים הקרובים", "weeks": "בשבועות הקרובים", "months": "בחודשים הקרובים"}
WHY_HE["insider"] = ("מנהלים ובעלי מניות גדולים מדווחים על כל קנייה ומכירה. קנייה בכסף שלהם היא אות חיובי חזק; "
                     "מכירה נפוצה יותר ופחות משמעותית, במיוחד כשהיא לפי תוכנית מכירות קבועה מראש.")
WHY_HE["filing"] = "דיווח רשמי של החברה לרשות לניירות ערך או לבורסה. מקור ראשון ומדויק, לפני הכתבות."
WHY_HE["delay"] = ("דחייה של מהלך מתוכנן (השקה, חזרה לקו טיסה, עסקה או פרויקט) מזיזה הכנסות צפויות קדימה "
                   "ומעלה ספק לגבי לוח הזמנים של החברה.")
WHY_HE["social"] = ("קפיצה פתאומית במספר הפוסטים על מניה ברשתות של משקיעים פרטיים מקדימה לפעמים תנודה חדה, "
                    "לשני הכיוונים. זה אות לתשומת לב, פחות לכיוון.")
TYPE_LABELS = {
    "earnings": "דוחות ותחזיות", "deal": "רכישה או מיזוג", "contract": "חוזה או הזמנה", "legal": "תביעה או רגולציה",
    "dilution": "גיוס הון או מכירת מניות", "analyst": "המלצת אנליסטים", "management": "שינוי בהנהלה",
    "ipo": "הנפקה", "product": "מוצר או אבן דרך", "insider": "עסקאות מנהלים", "filing": "דיווח רשמי", "delay": "דחייה או עיכוב",
    "social": "רשתות חברתיות", "statement": "הצהרת הנהלה", "macro": "מאקרו", "geopolitics": "גיאופוליטיקה", "other": "חדשות",
    "dividend": "דיבידנד",
}
WHY_HE["dividend"] = ("דיבידנד הוא כסף שהחברה מחלקת לבעלי המניות. ביום האקס מחיר המניה יורד בערך בסכום הזה, וזו לא ירידה: "
                      "הכסף מגיע למי שהחזיק במניה יום לפני כן.")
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
    # "subject": the company must be named before the keyword ("AMD acquires X"), so a story where
    # someone else buys or merges ("Ark buys Tesla after SpaceX merger talks... adds AMD") does not count
    {"type": "deal", "label": "רכישה או מיזוג", "dir": 1, "weight": 3, "subject": True,
     "kw": ["to acquire", "acquires", "acquisition of", "merger with", "takeover of", "agrees to buy",
            "רוכשת את", "רכישת", "מיזוג עם", "תרכוש את", "רכשה את"],
     "skip": ["buys shares", "buys stock", "adds shares", "stake in", "קנה מניות", "talks collapse"]},
    {"type": "contract", "label": "חוזה או הזמנה גדולה", "dir": 1, "weight": 3, "subject": True,
     "kw": ["wins contract", "awarded", "contract worth", "order worth", "signs deal", "partnership", "secures contract",
            "lands contract", "wins order", "receives order", "army contract", "navy contract", "air force contract",
            "pentagon contract", "defense contract", "government contract", "contract from", "contracts to supply",
            "זכתה בחוזה", "חוזה בהיקף", "הזמנה בהיקף", "עסקת ענק", "חתמה על הסכם", "שיתוף פעולה"]},
    {"type": "legal", "label": "תביעה, חקירה או רגולציה", "dir": -1, "weight": 3,
     "kw": ["lawsuit", "sued", "probe", "investigation", "antitrust", "fined", "subpoena",
            "תביעה", "חקירה", "קנס", "תובענה ייצוגית", "הגבלים"]},
    {"type": "dilution", "label": "גיוס הון או מכירת מניות", "dir": -1, "weight": 2,
     "kw": ["secondary offering", "share sale", "lock-up", "lockup", "insider sells", "dilution",
            "הנפקת מניות", "הצעת מכר", "בעלי עניין מכרו", "דילול"]},
    {"type": "analyst", "label": "שדרוג אנליסטים", "dir": 1, "weight": 2,
     "kw": ["upgraded", "upgrades to", "upgrade to buy", "upgrades shares", "raises price target", "raises target",
            "price target raised", "boosts price target", "lifts price target", "initiated at buy", "initiates with buy",
            "העלאת המלצה", "העלה את מחיר היעד", "העלה את המלצת", "המלצת קנייה"]},
    {"type": "analyst", "label": "המלצה חיובית שנשמרה", "dir": 1, "weight": 1,
     "kw": ["reiterates outperform", "reiterates buy", "maintains buy", "maintains overweight", "maintains outperform",
            "reiterates overweight"]},
    {"type": "analyst", "label": "הורדת המלצה", "dir": -1, "weight": 2,
     "kw": ["downgraded", "downgrades to", "downgrade to", "cuts price target", "lowers price target", "lowers target",
            "price target cut", "initiated at sell", "הורדת המלצה", "הוריד את מחיר היעד", "הוריד את המלצת"]},
    {"type": "management", "label": "שינוי בהנהלה", "dir": -1, "weight": 2,
     "kw": ["ceo resigns", "steps down", "ousted", "cfo leaves", "התפטר", "פורש מתפקידו", "מנכ\"ל חדש"]},
    {"type": "ipo", "label": "התקדמות להנפקה", "dir": 0, "weight": 4,
     "kw": ["files for ipo", "ipo date", "ipo price", "prices ipo", "to go public", "s-1",
            "תשקיף", "מועד ההנפקה", "מחיר ההנפקה", "אישרה את ההנפקה", "הנפקה בבורסה"]},
    # What a CEO, founder or controlling shareholder says in public can move the stock by itself
    # (lesson of 7.12.2026: the Anthropic CEO's post backing a conditional global AI pause).
    # "leader": counts only when a leader is named, or the words CEO / founder / chairman appear
    {"type": "statement", "label": "הצהרת הנהלה", "dir": 0, "weight": 3, "leader": True,
     "kw": ["ceo says", "ceo said", "ceo warns", "ceo calls for", "founder says", "chairman says", "in a post on x",
            "posted on x", "wrote on x", "tweeted", "in an interview", "testif", "open letter", "essay",
            "מנכ\"ל", "היו\"ר", "המייסד", "בעל השליטה", "בראיון", "צייץ", "פוסט ב-x", "במכתב"]},
    {"type": "statement", "label": "הצהרה על עצירה או האטה", "dir": -1, "weight": 4, "leader": True,
     "kw": ["calls for a pause", "backs a pause", "backs pause", "supports a pause", "global pause", "moratorium",
            "calls to halt", "urges slowdown", "קורא להשהות", "תומך בהשהיה", "הפסקה עולמית", "השהיה עולמית"]},
    {"type": "product", "label": "מוצר או אבן דרך", "dir": 1, "weight": 2, "subject": True,
     "kw": ["launches", "unveils", "releases new", "debuts", "השיקה", "חשפה", "משיקה"],
     "skip": ["despite", "למרות", "delays", "postpones", "דוחה"]},
    {"type": "delay", "label": "דחייה או עיכוב", "dir": -1, "weight": 2, "subject": True,
     "kw": ["delays", "postpones", "pushes back", "דוחה את", "נדחה", "עיכוב ב"]},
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
     "kw": ["escalation", "missile attack", "strikes on", "war with", "הסלמה", "מתקפת טילים", "מלחמה עם"], "is": war.about, "skip": ["trade war", "price war", "מלחמת סחר", "מלחמת הסחר"],
     "effect": {"defense": 1, "aviation": -1}},          # banks: neither way, see war.py
    {"type": "geopolitics", "label": "רגיעה ביטחונית", "weight": 3,
     "kw": ["ceasefire", "truce", "peace deal", "הפסקת אש", "הסכם שלום", "רגיעה"], "is": lambda title: bool(war.CALM.search(title)),
     "effect": {"banks": 1, "defense": -1, "aviation": 1}},
    {"type": "macro", "label": "מגבלות יצוא שבבים", "weight": 3,
     "kw": ["chip export", "export controls", "export curbs", "מגבלות יצוא"],
     "effect": {"ai": -1, "tech": -1, "chips": -1}},
    *home.RULES,           # whether Tel Aviv opens, the Bank of Israel in an emergency, the country's rating, the airport
]
QUALITY = {  # how much a source counts
    "reuters": 1.0, "bloomberg": 1.0, "wsj": 1.0, "wall street journal": 1.0, "financial times": 1.0,
    "cnbc": 0.9, "globes": 1.0, "גלובס": 1.0, "calcalist": 1.0, "כלכליסט": 1.0, "themarker": 1.0,
    "דה מרקר": 1.0, "bizportal": 0.9, "ביזפורטל": 0.9, "ynet": 0.8, "sec.gov": 1.0, "maya": 1.0,
    "barron": 0.9, "marketwatch": 0.8, "yahoo": 0.8, "times of israel": 0.8, "ice": 0.7,
    "breaking defense": 0.8, "defensescoop": 0.8, "defense news": 0.8, "war zone": 0.8, "axios": 0.8, "מעריב": 0.7, "ישראל דיפנס": 0.8,
}
DEFAULT_QUALITY = 0.6
DIR_HE = {"up": "צפויה לעלות", "down": "צפויה לרדת", "flat": "ללא כיוון ברור"}
DIR_ICON = {"up": "🟢", "down": "🔴", "flat": "⚪"}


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


LEADER_WORDS = ["ceo", "founder", "chairman", "chairwoman", "chief executive", "מנכ\"ל", "מנכ״ל", "מייסד", "יו\"ר",
                "יו״ר", "בעל השליטה"]


def match_rule(text, rules, names=(), leaders=()):
    """The strongest rule whose keywords appear in the headline. names: how the company is written
    (for rules that need it named first); leaders: its leaders (for rules about what a leader said). A rule may also have "is",
    a test of the whole headline (war.about)."""
    t = text.lower()
    # amounts are taken out, so "wins $1.2 billion contract" reads as "wins contract"
    t = re.sub(r"\s+", " ", re.sub(r"(?:us)?\$\s?[\d.,]+\s?(?:billion|million|bn|m|b)?|[\d.,]+\s?(?:billion|million|מיליארד|מיליון)(?: dollars| דולר| ש\"ח)?", " ", t))
    bare = t
    for n in names:
        if n:
            bare = bare.replace(n, " ")
    bare = re.sub(r"\s+", " ", bare)
    best = None
    for r in rules:
        if "need" in r and not any(k in t for k in r["need"]):
            continue
        if any(k in t for k in r.get("skip", [])):
            continue
        hits = [0] if r.get("is") and r["is"](text) else [t.find(k) for k in r["kw"] if k in t]
        if not hits and not r.get("subject"):     # "raises Palantir price target" reads as "raises price target"
            hits = [0 for k in r["kw"] if k in bare]
        if not hits:
            continue
        if r.get("subject") and names:
            first = min((t.find(n) for n in names if n and n in t), default=-1)
            if first < 0 or first > min(hits):
                continue
        named = [x.lower() for x in leaders] + [x.split()[-1].lower() for x in leaders if len(x.split()[-1]) >= 4]
        if r.get("leader") and not any(w in t for w in LEADER_WORDS + named):
            continue
        if best is None or r["weight"] > best["weight"]:
            best = r
    return best


def impact_word(d):
    return "up" if d > 0 else "down" if d < 0 else "flat"


# ---- data sources (each returns plain data; failures return empty) ----------
@net.boxed(40)
def fetch_prices(ticker):
    """The last 3 months: daily closes [(datetime, close)], their currency, quarter-hour closes of the last days, daily
    volumes, and the dividends {ex-dividend day: amount}, which are not taken out of the closes (see dividends.py)."""
    import yfinance as yf
    tk = yf.Ticker(ticker)
    hist = tk.history(period="3mo", interval="1d", auto_adjust=False)
    divs = dividends.read(tk, hist)
    closes = [(idx.to_pydatetime(), float(c)) for idx, c in hist["Close"].dropna().items()]
    volumes = [float(v) for v in hist["Volume"].fillna(0).tolist()] if "Volume" in hist else []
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
    return closes, currency, intraday, volumes, divs


@net.boxed(30)
def fetch_outside(ticker):
    """Quarter-hour prices of the last days with the trading outside regular hours in them: [(time, price)].
    Only outside.py reads these: they must not reach the daily bars, the paper account or the price alerts."""
    import yfinance as yf
    bars = yf.Ticker(ticker).history(period="5d", interval="15m", prepost=True, auto_adjust=False)
    return [(aware(t.to_pydatetime()), float(c)) for t, c in bars["Close"].dropna().items()]


def tidy_facts(f):
    """The key facts without profit multiples that say nothing: one of a company that expects a loss, and a Tel Aviv
    share's expected one where Yahoo set its price in agorot against a forecast in dollars (5,878 for Next Vision, whose
    multiple on the last year's profit is 36)."""
    pe, fpe = f.get("pe"), f.get("fpe")
    if isinstance(fpe, (int, float)) and (fpe <= 0 or (str(f.get("currency")).upper() == "ILA"
                                                       and not (isinstance(pe, (int, float)) and pe / 3 < fpe < pe * 3))):
        f.pop("fpe")
    return f


FUND_V = 3                   # of the key facts kept a day: one higher and they are read again


def last_report(info, now=None):
    """The last quarter a company published, from Yahoo's facts: {"q": the day it ended, "rev", "eps": how much its sales and its
    profit grew against the same quarter a year before (Yahoo's "Quarterly Revenue / Earnings Growth (yoy)"), "net": the net
    profit of its last twelve months in percent of the sales, only where it agrees with the two sums it is made of, "cash",
    "debt"}. What is missing, out of any reason or not the last any more is left out. Cash and debt only where the books are
    kept in the currency of the share, so that a sum is never shown in the wrong one, and not for a bank, whose deposits are
    debt. Until Dec 31 2026 an analysis knew the last results only from headlines, and of Nvidia's quarter of October the
    archive held none."""
    num_ = lambda k, lo, hi: info[k] if isinstance(info.get(k), (int, float)) and lo <= info[k] <= hi else None
    try:
        ended = datetime.fromtimestamp(int(info["mostRecentQuarter"]), timezone.utc).date()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return {}
    # the quarter after it: when its results had to be out by now (within two months, three at the end of the books' year), this
    # one is not the last. On its first day the page had Aryt's June quarter for the last, a month after September's was out.
    try:
        year_end = datetime.fromtimestamp(int(info["lastFiscalYearEnd"]), timezone.utc).month
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        year_end = 12
    after = ended + timedelta(days=91)
    due = after + timedelta(days=95 if (after - timedelta(days=10)).month == year_end or (after + timedelta(days=5)).month == year_end else 65)
    if not ended <= (now or datetime.now(timezone.utc)).date() <= due:
        return {}
    pc = lambda x: None if x is None else round(100 * x, 1)
    net, sales, profit = num_("profitMargins", -20, 1), num_("totalRevenue", 1, 1e15), num_("netIncomeToCommon", -1e15, 1e15)
    if None in (net, sales, profit) or abs(profit / sales - net) > max(0.02, 0.1 * abs(net)):
        net = None
    out = {"rev": pc(num_("revenueGrowth", -1, 20)), "eps": pc(num_("earningsQuarterlyGrowth", -1, 20)), "net": pc(net)}
    same = (str(info.get("financialCurrency")).upper(), str(info.get("currency")).upper()) in (("USD", "USD"), ("ILS", "ILA"), ("ILS", "ILS"))
    if same and "bank" not in str(info.get("industry") or "").lower():
        cap = info.get("marketCap") or 0
        out.update(cash=num_("totalCash", 0, 3 * cap), debt=num_("totalDebt", 0, 20 * cap))
    out = {k: v for k, v in out.items() if v is not None}
    return dict(out, q=ended.isoformat()) if out else {}


@net.boxed(30)
def fetch_fundamentals(ticker):
    """Slow-changing facts about a listed company, read once a day: size, valuation, yearly range,
    analyst targets, its last published quarter and the next earnings date."""
    import yfinance as yf
    tk = yf.Ticker(ticker)
    info = tk.info or {}
    keys = {"marketCap": "marketCap", "trailingPE": "pe", "forwardPE": "fpe", "fiftyTwoWeekHigh": "hi52",
            "fiftyTwoWeekLow": "lo52", "averageVolume": "avgVol", "targetMeanPrice": "target",
            "targetHighPrice": "targetHi", "targetLowPrice": "targetLo", "numberOfAnalystOpinions": "analysts",
            "recommendationKey": "rec", "dividendYield": "divYield", "beta": "beta", "sector": "sector",
            "industry": "industry", "financialCurrency": "finCurrency", "currency": "currency"}
    out = tidy_facts({v: info[k] for k, v in keys.items() if info.get(k) not in (None, "", "none")})
    last = info.get("regularMarketPrice") or info.get("currentPrice")
    div = dividends.announced(info, last / (100 if str(info.get("currency")).upper() == "ILA" else 1) if last else None)
    if div:
        out["div"] = div
    quarter = safe(last_report, info)
    if quarter:
        out["report"] = quarter
    try:
        cal = tk.calendar or {}
        dates = cal.get("Earnings Date") if isinstance(cal, dict) else None
        if dates:
            out["earnings"] = str(dates[0])[:10]
        if isinstance(cal, dict):
            for k, v in (("Earnings Average", "epsEst"), ("Revenue Average", "revEst")):
                if isinstance(cal.get(k), (int, float)):
                    out[v] = cal[k]
    except Exception:
        pass
    return out


INDUSTRY_CATEGORY = (("semiconductor", "chips"), ("bank", "banks"), ("aerospace & defense", "defense"), ("airline", "aviation"),
                     ("airport", "aviation"), ("software", "tech"), ("internet", "tech"), ("information technology", "tech"),
                     ("computer", "tech"), ("consumer electronics", "tech"))


def category_of(facts):
    """The watchlist category that fits a company's industry (Yahoo's wording), or None. The category decides
    which macro news counts for a stock and which stocks it is compared with."""
    ind = str((facts or {}).get("industry") or "").lower()
    return next((cat for word, cat in INDUSTRY_CATEGORY if word in ind), None)


@net.boxed(20)
def fetch_symbol(name):
    """Look a company up on Yahoo Finance: {symbol, name, exchange} or None."""
    r = requests.get("https://query2.finance.yahoo.com/v1/finance/search", headers=UA, timeout=20,
                     params={"q": name, "quotesCount": 5, "newsCount": 0})
    for q in r.json().get("quotes", []):
        if q.get("quoteType") == "EQUITY" and q.get("symbol"):
            return {"symbol": q["symbol"], "name": q.get("longname") or q.get("shortname") or name,
                    "exchange": q.get("exchDisp") or ""}
    return None


TG = {"chat": None, "claimed": False, "status": ""}   # chat found automatically when TELEGRAM_CHAT_ID is not set


def b_(name):
    """Hebrew "in" before a name: "בבנק הפועלים", but "ב-AMD"."""
    return ("ב" if HEB_RE.match(name or "") else "ב-") + (name or "")


def why_for(rule):
    if not rule:
        return ""
    return WHY_MACRO.get(rule["label"]) or WHY_HE.get(rule["type"], "")


# How names are written in Hebrew, so the free translator keeps them instead of translating the words
# ("Anthropic bars Claude..." came back as "ברים אנתרופיים...").
NAMES_HE = {"Anthropic": "אנתרופיק", "Palantir": "פלנטיר", "Kratos": "קרטוס", "Karman": "קרמן", "Nvidia": "אנבידיה",
            "NVIDIA": "אנבידיה", "Claude": "Claude", "OpenAI": "OpenAI", "Elbit Systems": "אלביט מערכות",
            "Elbit": "אלביט", "Rafael": "רפאל", "El Al": "אל על", "Bank Hapoalim": "בנק הפועלים", "Hapoalim": "הפועלים",
            "Israel Aerospace Industries": "התעשייה האווירית", "Anduril": "אנדוריל", "AeroVironment": "AeroVironment",
            "Next Vision": "נקסט ויז'ן", "Aryt": "ארית", "Bet Shemesh Engines": "מנועי בית שמש",
            "Advanced Micro Devices": "AMD", "Jensen Huang": "ג'נסן הואנג", "Dario Amodei": "דריו אמודיי"}
# Firms a Hebrew headline may name in place of the one it is about, and how an English one writes them
FIRMS_HE = {"אנבידיה": "nvidia|nvda", "פלנטיר": "palantir|pltr", "אנתרופיק": "anthropic|claude", "קרטוס": "kratos|ktos", "קרמן": "karman|krmn",
            "אנדוריל": "anduril", "אלביט": "elbit|eslt", "רפאל": "rafael", "אל על": "el al", "ארית": "aryt", "עשות": "ashot", "פליר": "flir",
            "התעשייה האווירית": r"israel aerospace|\biai\b", "בנק הפועלים": "hapoalim", "בנק לאומי": "leumi", "דיסקונט": "discount",
            "אינטל": "intel|intc", "ברודקום": "broadcom|avgo", "קוואלקום": "qualcomm|qcom", "מיקרון": r"micron|\bmu\b", "סופר ?מיקרו": "super ?micro|smci",
            "אורקל": "oracle|orcl", "גוגל": "google|alphabet|goog", "אלפאבית": "alphabet|google|goog", "מיקרוסופט": "microsoft|msft",
            "אמזון": "amazon|amzn|aws", "אפל": "apple|aapl", "טסלה": "tesla|tsla", "לוקהיד": "lockheed|lmt", "בואינג": "boeing",
            "נורת'?רופ": "northrop", "ריית'?און": "raytheon|rtx", "ריינמטאל": "rheinmetall", "ארקיע": "arkia", "ישראייר": "israir"}
GENERIC_HE = {"בנק", "מנועי", "חברת", "קבוצת", "תעשיות", "תעשייה", "מערכות", "בית"}      # words many companies share


def he_name(st):
    """A company's name as a Hebrew text should have it: אנבידיה for NVIDIA, ארית תעשיות for Aryt, AMD for AMD."""
    name = st.get("name") or ""
    if HEB_RE.search(name):
        return name
    both = f"{name} {st.get('nameEn') or ''}"
    return next((he for en, he in NAMES_HE.items() if re.search(rf"\b{re.escape(en)}\b", both)), name)


def wrong_name(title, he, st):
    """The firm a Hebrew headline puts in place of the company its English original names, or "". On Dec 25 2026 a piece
    on Aryt's dividend was shown as one on Ashot Ashkelon's, and a price target for AMD as one for Nvidia. A Hebrew
    headline that only leaves the company out is well enough: its card carries the company's name."""
    def soft(t):                                 # קארמן and קרמן are one name
        return re.sub("[אוי'\"׳״]", "", t)
    marks = [str(m).lower() for m in list(st.get("match") or []) + [st.get("display") or ""] if m]
    low, text = (title or "").lower(), str(he or "").lower()
    at = any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", low) for w in marks if not HEB_RE.search(w))
    if HEB_RE.search(title or "") or not at:
        return ""
    known = {he_name(st).lower(), *marks}
    for w in he_name(st).lower().split():
        w = w[1:] if w.startswith("ה") and len(w) > 4 else w
        if len(w) >= 3 and w not in GENERIC_HE:
            known.add(w)
    if any(w in text or (len(soft(w)) >= 3 and soft(w) in soft(text)) for w in known):
        return ""
    return next((firm for firm, en in FIRMS_HE.items()
                 if re.search(rf"(?<![א-ת])[ובלהמשכ]{{0,2}}{firm}(?![א-ת])", text) and not re.search(en, low)), "")


def figures_of(text):
    return {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", str(text or "")) if x.replace(",", "")}


def misfit(title, he, snippet="", st=None):
    """Why this Hebrew cannot be of this English headline, in a word, or "". "other": a figure of ten and more that neither the headline nor
    the article's first lines hold: on Dec 26 2026 "China Vows Retaliation Against US Chip Export Controls" came back with the Hebrew of
    another item, on 250 billion dollars of chips for SpaceX. "name": another firm in place of the one the headline names; in the
    news on the whole market, which belongs to no company, "NVDA Tightens Chip Export Controls" was Anthropic's on Dec 18."""
    if HEB_RE.search(title or "") or not he:
        return ""
    if st and wrong_name(title, he, st):
        return "name"
    given = f"{title} {snippet or ''}"
    low, text = given.lower(), str(he).lower()
    if not st:
        said = [f for f in FIRMS_HE if re.search(rf"(?<![א-ת])[ובלהמשכ]{{0,2}}{f}(?![א-ת])", text)]
        if any(not re.search(FIRMS_HE[f], low) for f in said) and any(
                re.search(rf"(?<![a-z])(?:{en})(?![a-z])", low) and f not in said for f, en in FIRMS_HE.items()):
            return "name"
    known = figures_of(given)
    near = lambda x: any(abs(x - y * k) <= 0.06 * max(x, 1) for y in known for k in (1, 1000, 0.001, 100, 0.01))
    if any(x >= 10 and not 2000 <= x <= 2040 and not near(x) for x in figures_of(he)) and not re.search(r"fold|dozen|half|third|quarter|double|triple|\b(?:[ap]m|[ap]\.m)", low):
        return "other"
    return ""


CHIPS = re.compile(r"(?<![א-ת])([ובלהמשכ]{0,2})שנאי(ם)?(?![א-ת])")


COUNTED = re.compile(r"(?:שלב|קבוצה|כיתה|פרק|סעיף|צד|סדרה|סדרת|רמה|דרגה|מסלול|אופציה|תוכנית|תכנית|נספח|גרסה|מדד|ליגה|ליגת|מבנה|אזור|בניין|סוג|חלק|מניה|מניות|יום) $")        # after these a letter is a number


def whole_words(text):
    """A letter that the reader left standing alone, where there is no doubt what it was: the first letter of the word after it, written twice
    ("חתמה על ע עסקה"), a prefix that was parted from its word ("בזמן ש לקוחות"), or what is left of "claimed" ("הסמנכ״ל ט כי"). The model that mends
    broken words made "חתמה על ענקית עסקה" of the first on Jan 2 2027, and was not believed on two others, for it had changed more than the word."""
    def fix(m):
        nxt = re.match(r" ([א-ת])[א-ת]", text[m.end():])
        return m[0] if not nxt or COUNTED.search(text[:m.start()]) else "" if nxt[1] == m[0] and m[0] not in "ה" else m[0] + "\0" if m[0] in "ושבלמכה" else "טען" if m[0] == "ט" and text[m.end():].startswith(" כי ") else m[0]
    out = hebrew.LONE.sub(fix, text)
    return re.sub(r"  +", " ", out.replace("\0 ", "")).replace("\0", "") if out != text else text


def right_word(text, about):
    """Words that came out wrong more than once, put right where the English (about) leaves no doubt: chips as שנאים, which are
    electrical transformers (three headlines from Dec 11 to Jan 1), a contract won as בחוזק, "with strength", and letters left alone. And two
    that came once, to be read by the owner: testimony as העדפה, "preference", and מניית cut in two."""
    text = whole_words(text) if text and hebrew.LONE.search(text) else text
    if text and "שנאי" in text and "transformer" not in about.lower() and re.search(r"chip|gpu|semiconductor|nvidia|שבב", about, re.I):
        text = CHIPS.sub(lambda m: m[1] + ("שבבים" if m[2] else "שבב"), text)
        text = re.sub(r"(?<![א-ת])([ובלמשכ]{0,2}ה?שבבים) וה?שבבים(?![א-ת])", r"\1", text)
    if text and "העדפה של" in text and re.search(r"testif|testimony|(?<![א-ת])[והש]?העיד[הו]?(?![א-ת])", about, re.I):
        text = re.sub(r"(?<![א-ת])העדפה של(?![א-ת])", "עדות של", text)
    if text and "קלאוד" in text and "claude" in about.lower():          # the model's name, and not Google's cloud
        text = re.sub(r"(?<![א-ת])([ובלמשכה]{0,2})קלאוד(?![א-ת])", lambda m: (m[1] + "-" if m[1] else "") + "Claude", text)
    if text and "מני " in text:
        text = re.sub(r"(?<![א-ת])([ובלמשכה]{0,2})מני (?:עת|ית)(?![א-ת])", r"\1מניית", text)
    return re.sub(r"(?<![א-ת])(זכ(?:תה|ה|ו)) בחוזק(?= [א-ת])", r"\1 בחוזה", text) if text else text


OUTLET_HE = re.compile(r"(?:\s+[-|–]\s+[^-|–]{2,25})?\s+[-|–]\s+(?:TheMarker|Ynet|ynet|כלכליסט|גלובס|מעריב|ישראל היום|וואלה!?[^-|–]{0,12}|N12|ice|אייס|ביזפורטל|Bizportal|פאנדר|Funder|דה מרקר|דבר|כאן חדשות|חדשות 13|רשת 13|חדשות 12)\s*$|\s+מאת Investing\.com\s*$")


ABROAD_HE = re.compile(r"[\u0400-\u04ff\u0600-\u06ff]|vietnam\.vn|orcarouter|traders union|hebrew news|aurora|אורורה", re.I)      # Hebrew by machine


def own_hebrew(title, he, source=""):
    """How a headline that was published in Hebrew is written here. source: an Israeli paper's is left in its editors' own words, without the
    outlet's name: of the 237 kept on Jan 2 2027 the reader had reworded 226, and 27 lost a figure on the way ("ירידה חדה בשקל מול הדולר
    והיורו"), a plant that moves within Ashdod moved to it, and two had a word misspelled. A machine's Hebrew from abroad, and a headline that is cut or all but
    empty, have the reader's wording; and the headline itself again when a word of that looks like one of its words gone wrong:
    "ירידה ברווחי אל-על" came back as "ירידה ברוחי אל על", "מאות עובדים" as "ומא עובדים"."""
    plain = re.sub(r"\s+", " ", OUTLET_HE.sub("", str(title or ""))).strip()
    if source and not ABROAD_HE.search(source) and len(re.findall(r"[א-ת]", plain)) >= 15 and not plain.endswith(("...", "…")):
        return re.sub(r'(?<=[א-ת])"(?=[א-ת])', "״", plain)
    split = lambda t: [w.strip("'") for w in re.findall(r"[א-ת](?:[א-ת'\"]*[א-ת])?", str(t).replace("״", '"').replace("׳", "'"))]
    bare = lambda w: {w} | {w[k:] for k in (1, 2) if len(w) - k >= 2 and re.fullmatch(r"[ובלהמשכ]+", w[:k])}
    own = [x for w in split(plain) for x in bare(w)]
    for w in split(he):
        if len(w) < 3 or bare(w) & set(own) or '"' in w:
            continue
        for o in own:
            cut = len(o) >= 4 and any(len(x) >= 2 and o.startswith(x) and len(o) - len(x) >= 2 for x in bare(w)) and len(w) <= 4
            if cut or (len(o) >= 5 and len(w) == len(o) - 1 and SequenceMatcher(None, w, o, autojunk=False).ratio() >= 0.9 and w[0] == o[0] and w[-1] == o[-1]):
                return plain
    return he


STOP = set("the a an and or of to in on for with by as at from its after over into is are was be will new says said "
           "stock stocks shares share inc corp company co ltd".split())


def words(title, drop=()):
    """The meaningful words of a headline, cut to their first 5 letters so "break" and "breaking" match."""
    out = set()
    for w in re.findall(r"[a-z0-9\u0590-\u05ff]{3,}", title.lower()):
        if w in STOP or w in drop:
            continue
        out.add(w[:5])
    return out


# A site's index page of everything it wrote about a name, which a news search returns as if it were an article
# ("אלביט מערכות - כל הכתבות והמידע הקשורים לאלביט מערכות - עמוד 90"): 7 of the 589 items stored on Dec 22. And the quote
# page of one option, known by the contract's symbol ("AMD Feb 2027 670.000 call (AMD270219C00670000) interactive stock
# chart"): on the morning of Jan 1, 2027 they were 17 of the 25 headlines waiting for the reader.
NOT_NEWS_RE = re.compile(r"כל הכתבות והמידע|[-–|] עמוד \d+\s*$|\b[A-Z]{1,6}\d{6}[CP]\d{8}\b")


def retain_events(events, now):
    """Which news items stay in memory, newest first. Until Dec 19 it was simply the newest 400 of all stocks
    together: two heavily covered stocks (Nvidia and Anthropic, 291 of the 400) pushed everything else out
    within 31 hours. A stock's score, built to weigh news for ten days, saw one day of it, and no item lived
    long enough for the price reaction after it to be measured. Now each stock keeps its own newest items and,
    beyond them, the ones that matter most (one story at most twice), for up to 12 days, or 30 for a weighty
    item with a long effect. The ceiling on all together takes from those who have the most. Until Jan 2 2027 it cut the
    oldest of all: it was reached on Dec 31, and in the first night with more papers Bet Shemesh, which has two items a
    month, lost both, one of them a deal of seven years, to the hundredth headlines on Anthropic and on the war."""
    by = {}
    for e in sorted(events, key=lambda e: e["at"], reverse=True):
        if NOT_NEWS_RE.search(e.get("title") or ""):
            continue
        age = now - parse_iso(e["at"])
        long = e.get("weight", 1) >= 3 and e.get("horizon") in ("weeks", "months")
        if age <= timedelta(days=KEEP_DAYS_LONG if long else KEEP_DAYS):
            by.setdefault(e["stockId"], []).append(e)
    kept = []                       # a list for each stock, in the order in which its items would be given up, the last first
    for evs in by.values():
        head, tail = evs[:KEEP_NEWEST], evs[KEEP_NEWEST:]
        tail.sort(key=lambda e: (bool(e.get("important")), e.get("weight", 1) >= 3, bool(e.get("dir")),
                                 e.get("weight", 1), e["at"]), reverse=True)
        stories = {}
        for e in head:
            stories[e.get("story") or e["id"]] = stories.get(e.get("story") or e["id"], 0) + 1
        for e in tail:
            if len(head) >= KEEP_PER_STOCK:
                break
            k = e.get("story") or e["id"]
            if stories.get(k, 0) < 2:
                stories[k] = stories.get(k, 0) + 1
                head.append(e)
        kept.append(head)
    most = KEEP_PER_STOCK
    while sum(min(len(head), most) for head in kept) > MAX_EVENTS:
        most -= 1
    return sorted((e for head in kept for e in head[:most]), key=lambda e: e["at"], reverse=True)


ROOM_V = 1                 # bring_back was done


def bring_back(events, rows, stocks_by_id, now):
    """Once: the headlines that the ceiling took from the stocks that have few (retain_events), out of the archive, which keeps neither an
    explanation nor a link. Not an old story, and not what was gathered later about the months before (backfill)."""
    have, count = {e["id"] for e in events}, {}
    for e in events:
        count[e["stockId"]] = count.get(e["stockId"], 0) + 1
    return [dict(e, summary="", impact=impact_word(e.get("dir", 0)), important=False, url="") for e in rows
            if e["stockId"] in stocks_by_id and count.get(e["stockId"], 0) < KEEP_NEWEST and e["id"] not in have and not e.get("past")
            and e.get("via") != "backfill" and timedelta(0) <= now - parse_iso(e.get("foundAt") or e["at"]) and now - parse_iso(e["at"]) <= timedelta(days=KEEP_DAYS_LONG)]


def still_shown(stored, kept, told_log, now):
    """Headlines that rang in the last days and have left the memory: they stay on the page, marked ("shown"), and take no
    part in anything else. On Dec 24, 27 of the 89 headlines the owner had been sent since Dec 20 were no longer there,
    one of them from that morning. For half an hour that day they were kept in the memory itself, and stories that had
    been told lived longer for it: on the 292 headlines marked by hand that would have silenced two events."""
    rang = {(t["s"], t["t"]) for t in told_log or [] if now - parse_iso(t["at"]) <= timedelta(days=KEEP_RANG)}
    have = {e["id"] for e in kept}
    return [dict(e, shown=1) for e in stored if e["id"] not in have and (e["stockId"], (e.get("title") or "")[:140]) in rang]


def group_stories(events, names=None, hours=48):
    """Several outlets reporting the same thing become one story: same stock, close in time, and enough
    meaningful words shared (the company's own name does not count). Each event gets the id of its
    story's first report."""
    by_stock = {}
    for e in sorted(events, key=lambda x: x["at"]):
        mine = by_stock.setdefault(e["stockId"], [])
        drop = set()
        for n in (names or {}).get(e["stockId"], []):
            drop |= set(n.lower().split())
        w, at = words(e["title"], drop), parse_iso(e["at"])
        story = None
        for other_at, other_w, sid in reversed(mine):
            if (at - other_at) > timedelta(hours=hours):
                break
            if same_story(w, other_w):
                story = sid
                break
        e["story"] = story or e["id"]
        mine.append((at, w, e["story"]))


def secret(name):
    """A key as pasted into GitHub secrets, cleaned: spaces, line breaks and quotes around it are dropped,
    and when a whole message was pasted (BotFather's, say) the key itself is picked out of it."""
    raw = (os.environ.get(name) or "").strip().strip('"\'').strip()
    if not raw:
        return ""
    pattern = {"TELEGRAM_TOKEN": r"\d{6,12}:[A-Za-z0-9_-]{30,}", "GEMINI_API_KEY": r"AIza[0-9A-Za-z_-]{30,}",
               "GROQ_API_KEY": r"gsk_[0-9A-Za-z]{20,}"}.get(name)
    found = re.search(pattern, raw) if pattern else None
    return found.group(0) if found else re.sub(r"\s+", "", raw)


def tg_chat():
    return os.environ.get("TELEGRAM_CHAT_ID") or TG["chat"]


@net.boxed(25)
def fetch_commands(offset):
    """New Telegram messages from the owner: list of (update_id, text).
    Without TELEGRAM_CHAT_ID, the first private chat that writes to the bot becomes the owner's chat."""
    token = secret("TELEGRAM_TOKEN")
    if not token:
        TG["status"] = "no-token"
        return []
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20,
                     params={"offset": offset + 1, "timeout": 0})
    if r.status_code != 200:
        TG["status"] = f"error-{r.status_code}"   # 401: the token is wrong; 409: a webhook is set on the bot
        return []
    out = []
    for u in r.json().get("result", []):
        m = u.get("message") or {}
        c = m.get("chat") or {}
        if not tg_chat() and c.get("type") == "private" and c.get("id"):
            TG["chat"], TG["claimed"] = str(c["id"]), True
        chat = tg_chat()
        if chat and str(c.get("id")) == str(chat) and m.get("text"):
            said, replied = m["text"].strip(), (m.get("reply_to_message") or {}).get("text")
            out.append((u["update_id"], said + (amend.REPLY + replied if replied and amend.parse(said) else "")))
        else:
            out.append((u["update_id"], ""))   # someone else's message: skip it but move past it
    return out


@net.boxed(25)
def fetch_news(query, lang, window=None, fresh=False):
    """Headlines from Google News RSS: list of {title, source, url, at}. The last three days, or with
    window=(first day, last day) the headlines of those dates, or with fresh=True only the last day.
    Google ranks by relevance, not time, so on a busy name a new story can sit below older ones: the whole
    feed (up to 100) is read, and focus stocks also get a last-day search where nothing older competes."""
    import feedparser
    hl, gl, ceid = ("he", "IL", "IL:he") if lang == "he" else ("en-US", "US", "US:en")
    span = "when:1d" if fresh else "when:3d"
    if window:
        after = (datetime.fromisoformat(window[0]) - timedelta(days=1)).date().isoformat()
        before = (datetime.fromisoformat(window[1]) + timedelta(days=1)).date().isoformat()
        span = f"after:{after}+before:{before}"
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}+{span}&hl={hl}&gl={gl}&ceid={ceid}"
    if NEWS["paused"]:
        return []
    r = requests.get(url, headers=UA, timeout=20)
    if r.status_code != 200:
        NEWS["fail"] += 1
        return []
    NEWS["ok"] += 1
    feed = feedparser.parse(r.content)
    out = []
    for e in feed.entries[:100]:
        src = (e.get("source") or {}).get("title", "")
        title = e.get("title", "")
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        pp = e.get("published_parsed")
        at = datetime(*pp[:6], tzinfo=timezone.utc) if pp else datetime.now(timezone.utc)
        out.append({"title": title.strip(), "source": src, "url": e.get("link", ""), "at": at})
    return out


NEWS = {"fail": 0, "ok": 0, "paused": False}
SEARCH = {"engines": {}, "queries": {}, "n": 0}   # per run: what each engine and query found
NEWS_SECONDS = 150           # a scan searches for news so long at most. It takes 30 to 60 seconds; what a slow hour leaves out is searched first next time


@net.boxed(25)
def fetch_bing(query, lang):
    """Headlines from Bing News RSS: a second index, which catches stories Google News misses."""
    import feedparser
    from urllib.parse import urlparse, parse_qs
    params = {"q": query, "format": "rss", "setlang": "he" if lang == "he" else "en-US", "cc": "IL" if lang == "he" else "US"}
    r = requests.get("https://www.bing.com/news/search", params=params, headers=UA, timeout=20)
    if r.status_code != 200:
        return []
    out = []
    for e in feedparser.parse(r.content).entries[:30]:
        link = e.get("link", "")
        real = (parse_qs(urlparse(link).query).get("url") or [link])[0]
        src = e.get("news_source") or e.get("source", {}).get("title", "") or urlparse(real).netloc.replace("www.", "")
        pp = e.get("published_parsed")
        out.append({"title": e.get("title", "").strip(), "source": src, "url": real, "at": datetime(*pp[:6], tzinfo=timezone.utc) if pp else None,
                    "summary": sources.strip(e.get("summary", ""))})
    dated = [it for it in out if it["at"]]
    for it, at in zip(dated, sources.right_times([it["at"] for it in dated], sources.BING_CLOCK)):       # it says GMT and means Pacific time
        it["at"] = at
    return [dict(it, at=it["at"] or datetime.now(timezone.utc)) for it in out]


@net.boxed(25)
def fetch_yahoo(ticker):
    """Yahoo Finance's own headline feed for one ticker."""
    import feedparser
    from urllib.parse import urlparse
    r = requests.get("https://feeds.finance.yahoo.com/rss/2.0/headline", headers=UA, timeout=20,
                     params={"s": ticker, "region": "US", "lang": "en-US"})
    if r.status_code != 200:
        return []
    out = []
    for e in feedparser.parse(r.content).entries[:30]:
        pp = e.get("published_parsed")
        at = datetime(*pp[:6], tzinfo=timezone.utc) if pp else datetime.now(timezone.utc)
        link = e.get("link", "")
        out.append({"title": e.get("title", "").strip(), "url": link, "summary": sources.strip(e.get("summary", "")),
                    "source": "Yahoo Finance" if "yahoo" in link else urlparse(link).netloc.replace("www.", ""), "at": at})
    return out
SOURCES = {}     # how each outside source answered in this run, shown on the site
# the SEC asks automated readers to name themselves as "Name email" and refuses other formats
SEC_UA = {"User-Agent": "OrVaserman stock-watch " + (os.environ.get("SEC_CONTACT_EMAIL", "").strip()
                                                     or "OrVaserman@users.noreply.github.com"),
          "Accept-Encoding": "gzip, deflate"}
REDDIT_UA = {"User-Agent": "linux:stock-watch:1.0 (personal stock tracker)"}
FORM8K = {   # 8-K item: (kind, Hebrew label, direction, weight)
    "1.01": ("contract", "הסכם מהותי חדש", 1, 3), "1.02": ("contract", "סיום הסכם מהותי", -1, 3),
    "2.01": ("deal", "השלמת רכישה או מכירה", 0, 3), "2.02": ("earnings", "פרסום תוצאות", 0, 3),
    "2.05": ("other", "התייעלות או קיצוצים", 0, 2), "2.06": ("other", "מחיקת נכסים", -1, 3),
    "3.01": ("legal", "אזהרה על הוצאה מהמסחר", -1, 4), "4.02": ("legal", "הדוחות הקודמים לא אמינים", -1, 4),
    "5.02": ("management", "שינוי בהנהלה או בדירקטוריון", 0, 2), "8.01": ("filing", "אירוע אחר שדווח", 0, 1),
}


def make_event(stock_id, eid, at, kind, label, d, weight, title, title_he, url, source, summary=None,
               etype="filing", important=None):
    """An event that did not come from a news search (an official filing, a social-media spike)."""
    return {"id": eid, "stockId": stock_id, "at": at, "type": etype, "rule": kind, "label": label,
            "classifiedBy": etype, "title": title, "titleHe": title_he, "summary": summary or WHY_HE.get(kind, ""),
            "impact": impact_word(d), "dir": d, "weight": weight, "quality": 1.0 if etype == "filing" else 0.6,
            "important": weight >= 4 if important is None else important, "source": source, "url": url}


@net.boxed(45)
def sec_ciks():
    r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=SEC_UA, timeout=30)
    if r.status_code == 200:
        return {str(v["ticker"]).upper(): int(v["cik_str"]) for v in r.json().values()}
    t = requests.get("https://www.sec.gov/include/ticker.txt", headers=SEC_UA, timeout=30)   # the same list as text
    t.raise_for_status()
    return {a.upper(): int(b) for a, b in (ln.split("\t") for ln in t.text.splitlines() if "\t" in ln)}


@net.boxed(35)
def fetch_sec_recent(cik):
    """Everything EDGAR lists as recent for one company (about a thousand filings, several years)."""
    r = requests.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", headers=SEC_UA, timeout=30)
    r.raise_for_status()
    return r.json()["filings"]["recent"]


@net.boxed(35)
def fetch_sec_filings(cik):
    r = requests.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", headers=SEC_UA, timeout=30)
    r.raise_for_status()
    rec = r.json()["filings"]["recent"]
    keys = [k for k in ("accessionNumber", "filingDate", "acceptanceDateTime", "form", "primaryDocument", "items") if k in rec]
    return [{k: rec[k][i] for k in keys} for i in range(min(len(rec.get("form", [])), 40))]


def parse_form4(xml):
    """Who traded, and how much they bought and sold on the open market (codes P and S)."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)

    def tx(node, path):
        el = node.find(path) if node is not None else None
        return (el.text or "").strip() if el is not None and el.text else ""
    rel = root.find("reportingOwner/reportingOwnerRelationship")
    role = tx(rel, "officerTitle") or ("Director" if tx(rel, "isDirector") in ("1", "true") else "") \
        or ("10% owner" if tx(rel, "isTenPercentOwner") in ("1", "true") else "")
    out = {"owner": tx(root, "reportingOwner/reportingOwnerId/rptOwnerName").title(), "role": role,
           "buy": 0.0, "sell": 0.0, "plan": tx(root, "aff10b5One") in ("1", "true") or "10b5-1" in xml}
    for t in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = tx(t, "transactionCoding/transactionCode")
        try:
            value = float(tx(t, "transactionAmounts/transactionShares/value") or 0) * \
                float(tx(t, "transactionAmounts/transactionPricePerShare/value") or 0)
        except ValueError:
            continue
        if code == "P":
            out["buy"] += value
        elif code == "S":
            out["sell"] += value
    return out


@net.boxed(35)
def fetch_form4(cik, f):
    acc = f["accessionNumber"].replace("-", "")
    doc = re.sub(r"^xslF345X\d+/", "", f.get("primaryDocument") or "")
    r = requests.get(f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{doc}", headers=SEC_UA, timeout=30)
    r.raise_for_status()
    return parse_form4(r.text)


def money(v):
    return f"${v / 1e6:,.1f}M" if v >= 1e6 else f"${v / 1e3:,.0f}K"


def money_he(v):
    return f"{v / 1e6:,.1f} מיליון דולר" if v >= 1e6 else f"{v / 1e3:,.0f} אלף דולר"


FILED = {}                # {stock: when it filed an 8-K or figures}, this run (see told_long_ago)


def sec_events(stock, cik, known, now):
    """Official US filings of the last 3 days: material events (8-K), insider trades (Form 4),
    share offerings and activist stakes."""
    out = []
    for f in fetch_sec_filings(cik):
        try:
            at = datetime.fromisoformat(str(f.get("acceptanceDateTime", "")).replace("Z", "+00:00"))
        except ValueError:
            at = datetime.fromisoformat(f["filingDate"] + "T12:00:00+00:00")
        at = aware(at)
        if (now - at) > timedelta(days=3):
            continue
        acc, form, sid = f["accessionNumber"], f.get("form", ""), stock["id"]
        if form in ("8-K",) + FIGURES:
            FILED.setdefault(sid, set()).add(iso(at))        # also the ones that make no headline of their own
        eid = hashlib.sha1(f"{sid}{acc}".encode()).hexdigest()[:16]
        if eid in known:
            continue
        known.add(eid)
        url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm"
        name = stock.get("nameEn") or stock["name"]
        if form == "8-K":
            items = [i.strip() for i in str(f.get("items", "")).split(",") if i.strip() in FORM8K]
            if not items:
                continue
            kind, label, d, w = max((FORM8K[i] for i in items), key=lambda x: x[3])
            labels = "; ".join(FORM8K[i][1] for i in items)
            out.append(make_event(sid, eid, iso(at), kind, label, d, w, f"{name} 8-K: items {', '.join(items)}",
                                  f"{stock['name']} דיווחה לרשות ני\"ע האמריקאית: {labels}", url, "SEC 8-K",
                                  WHY_HE["filing"] + " " + WHY_HE.get(kind, "")))
        elif form == "4":
            t = safe(fetch_form4, cik, f)
            if not t or (t["buy"] < 50_000 and t["sell"] < 1_000_000):
                continue      # grants, option exercises and small sales say little
            who = f"{t['owner']}" + (f" ({t['role']})" if t["role"] else "")
            if t["buy"] >= t["sell"]:
                w = 4 if t["buy"] >= 1_000_000 else 3
                out.append(make_event(sid, eid, iso(at), "insider", "קנייה של בעל עניין", 1, w,
                                      f"{who} bought {money(t['buy'])} of {name} stock",
                                      f"קנייה של בעל עניין {b_(stock['name'])}: {who} קנה מניות בשווי {money_he(t['buy'])}", url, "SEC Form 4",
                                      important=w >= 3))
            else:
                w = 1 if t["plan"] else (3 if t["sell"] >= 10_000_000 else 2)
                note = " לפי תוכנית מכירות קבועה מראש" if t["plan"] else ""
                out.append(make_event(sid, eid, iso(at), "insider", "מכירה של בעל עניין", -1 if not t["plan"] else 0, w,
                                      f"{who} sold {money(t['sell'])} of {name} stock",
                                      f"מכירה של בעל עניין {b_(stock['name'])}: {who} מכר מניות בשווי {money_he(t['sell'])}{note}", url, "SEC Form 4"))
        elif form in ("S-1", "S-3", "S-3ASR", "424B5", "F-1", "F-3"):
            out.append(make_event(sid, eid, iso(at), "dilution", "תשקיף להנפקת ניירות ערך", -1, 2,
                                  f"{name} files {form} for a securities offering",
                                  f"{stock['name']} הגישה תשקיף ({form}) להנפקת ניירות ערך", url, "SEC " + form))
        elif form in ("SC 13D", "SCHEDULE 13D", "SC 13D/A", "SCHEDULE 13D/A"):
            out.append(make_event(sid, eid, iso(at), "insider", "משקיע פעיל מחזיק מעל 5%", 1, 3,
                                  f"Activist stake disclosed in {name} ({form})",
                                  f"משקיע דיווח על החזקה של מעל 5% ב-{stock['name']} בכוונה להשפיע ({form})", url, "SEC " + form))
    return out


@net.boxed(40)
def fetch_maya(now):
    """Immediate reports of Tel Aviv companies from the exchange's Maya system. Maya may refuse
    servers outside Israel; the site shows the source's state."""
    h = {"X-Maya-With": "allow", "Referer": "https://maya.tase.co.il/", "Origin": "https://maya.tase.co.il",
         "User-Agent": "Mozilla/5.0", "Accept": "application/json", "Content-Type": "application/json"}
    body = {"Page": 1, "GroupData": [], "DateFrom": (now - timedelta(days=2)).strftime("%Y-%m-%dT00:00:00.000Z"),
            "DateTo": now.strftime("%Y-%m-%dT23:59:59.000Z"), "IsBreakingAnnouncement": False,
            "IsForTaseMember": False, "Form": None, "CompanyId": None}
    r = requests.post("https://mayaapi.tase.co.il/api/report/filter", json=body, headers=h, timeout=30)
    if r.status_code != 200:
        SOURCES["maya"] = f"blocked-{r.status_code}"
        return []
    data = r.json()
    items = data if isinstance(data, list) else (data.get("Reports") or data.get("reports") or [])
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        comps = it.get("Companies") or []
        comp = it.get("CompanyName") or " ".join(str(c.get("Name", "")) for c in comps if isinstance(c, dict))
        subject = str(it.get("Subject") or it.get("Title") or it.get("FormDesc") or "")
        code = it.get("RptCode") or it.get("Id")
        pub = str(it.get("PubDate") or it.get("PublishDate") or "")
        if subject and code:
            out.append({"company": comp, "subject": subject, "code": code, "at": pub})
    SOURCES["maya"] = "ok" if out else "empty"
    return out


def maya_events(reports, stocks, known, now):
    out = []
    for rep_ in reports:
        text = f"{rep_['company']} {rep_['subject']}"
        for st in stocks:
            if not st.get("ticker", "").endswith(".TA"):
                continue
            if not names_it(text, [*st.get("match", []), st["name"]]):
                continue
            eid = hashlib.sha1(f"{st['id']}maya{rep_['code']}".encode()).hexdigest()[:16]
            if eid in known:
                continue
            known.add(eid)
            try:
                at = aware(datetime.fromisoformat(rep_["at"].replace("Z", "+00:00")))
                if not re.search(r"(Z|[+-]\d\d:?\d\d)$", rep_["at"]):
                    at = at.replace(tzinfo=IL)
            except ValueError:
                at = now
            r = match_rule(rep_["subject"], COMPANY_RULES, [x.lower() for x in st.get("match", [])])
            kind, label, d, w = (r["type"], r["label"], r["dir"], r["weight"]) if r else ("filing", "דיווח מיידי", 0, 2)
            out.append(make_event(st["id"], eid, iso(at), kind, label, d, w, rep_["subject"], rep_["subject"],
                                  f"https://maya.tase.co.il/reports/details/{rep_['code']}", "מאי\"ה",
                                  WHY_HE["filing"] + " " + (why_for(r) if r else "")))
    return out


BULL_WORDS = ("calls", "moon", "buy", "bull", "long", "undervalued", "breakout", "rocket", "yolo", "squeeze", "🚀")
BEAR_WORDS = ("puts", "short", "sell", "bear", "overvalued", "dump", "crash", "bagholder", "bubble")


@net.boxed(60)
def reddit_posts(terms):
    """Posts of the last day in the main investing communities that mention any of the terms.
    Needs a free Reddit app (REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET); Reddit refuses anonymous servers."""
    cid, sec_ = secret("REDDIT_CLIENT_ID"), secret("REDDIT_CLIENT_SECRET")
    if not cid or not sec_:
        SOURCES["reddit"] = "no-key"
        return None
    t = requests.post("https://www.reddit.com/api/v1/access_token", auth=(cid, sec_), headers=REDDIT_UA,
                      data={"grant_type": "client_credentials"}, timeout=20)
    if t.status_code != 200 or "access_token" not in t.json():
        SOURCES["reddit"] = f"error-{t.status_code}"
        return None
    r = requests.get("https://oauth.reddit.com/r/wallstreetbets+stocks+investing+StockMarket+options/search",
                     headers=dict(REDDIT_UA, Authorization="Bearer " + t.json()["access_token"]), timeout=30,
                     params={"q": " OR ".join(terms), "restrict_sr": 1, "sort": "new", "t": "day", "limit": 100,
                             "type": "link"})
    if r.status_code != 200:
        SOURCES["reddit"] = f"error-{r.status_code}"
        return None
    SOURCES["reddit"] = "ok"
    return [c.get("data", {}) for c in r.json().get("data", {}).get("children", [])]


def reddit_counts(posts, stocks):
    """Mentions per stock in the posts, and how many lean bullish or bearish."""
    out = {}
    for st in stocks:
        tick = st.get("display") or ""
        names = [n for n in [(st.get("nameEn") or "").split()[0] if st.get("nameEn") else ""] if len(n) >= 4]
        pat = re.compile(r"(?<![A-Za-z])\$?" + re.escape(tick) + r"(?![A-Za-z])") if len(tick) >= 2 else None
        c = bull = bear = 0
        for p in posts:
            text = f"{p.get('title', '')} {p.get('selftext', '')[:600]}"
            if (pat and pat.search(text)) or any(n.lower() in text.lower() for n in names):
                c += 1
                low = text.lower()
                bull += any(w in low for w in BULL_WORDS)
                bear += any(w in low for w in BEAR_WORDS)
        out[st["id"]] = {"count": c, "bull": bull, "bear": bear}
    return out


@net.boxed(25)
def fetch_sentiment(symbol):
    """Stocktwits bullish/bearish tags for a US symbol: (score -100..100, tagged count) or None."""
    r = requests.get(f"https://api.stocktwits.com/api/2/streams/symbol/{symbol}.json", headers=UA, timeout=20)
    if r.status_code != 200:
        return None
    bull = bear = 0
    msgs = r.json().get("messages", [])
    times = []
    for m in msgs:
        s = ((m.get("entities") or {}).get("sentiment") or {}).get("basic")
        bull += s == "Bullish"
        bear += s == "Bearish"
        try:
            times.append(datetime.fromisoformat(str(m.get("created_at", "")).replace("Z", "+00:00")))
        except ValueError:
            pass
    # how busy the stream is: messages per hour over the span of the latest messages
    rate = None
    if len(times) >= 10:
        span = (max(times) - min(times)).total_seconds() / 3600
        rate = round(len(times) / max(span, 0.25), 1)
    score = round(100 * (bull - bear) / (bull + bear)) if bull + bear >= 5 else None
    if score is None and rate is None:
        return None
    return score, bull + bear, rate, bull, bear


def send_telegram(text):
    """One message, in Telegram's HTML mode (bold names, links on the source's name). If Telegram cannot
    read the markup, the same text goes out plain rather than not at all."""
    token, chat = secret("TELEGRAM_TOKEN"), tg_chat()
    if not token or not chat:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    common = {"chat_id": chat, "disable_web_page_preview": "true"}
    if TG.get("silent"):                 # arrives without a sound
        common["disable_notification"] = "true"
    r = tg_post(url, dict(common, text=text[:TG_MAX], parse_mode="HTML"))
    if r is not None and r.status_code == 400:
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        r = tg_post(url, dict(common, text=plain[:TG_MAX]))
    if r is None or r.status_code != 200:
        TG["status"] = f"send-error-{r.status_code if r is not None else 'network'}"
    return r is not None and r.status_code == 200


TG_WAITS = (2, 6)      # seconds before the second and the third try


def tg_post(url, data):
    """One request to Telegram, tried again when the network or Telegram itself stumbles: the answer, or None when it
    could not be reached at all. A refusal (a wrong token, unreadable markup) is an answer and is not repeated."""
    r = None
    for wait in TG_WAITS + (0,):
        try:
            r = requests.post(url, timeout=20, data=data)
            if r.status_code != 429 and r.status_code < 500:
                return r
        except requests.RequestException as exc:
            print(f"[warn] telegram: {type(exc).__name__}")      # not its text: the address in it holds the token
        time.sleep(wait)
    return r


TG_MAX = 4000          # Telegram's limit is 4096 characters a message
TG_MAX_MESSAGES = 6    # per scan, so a busy news hour does not become a flood
RLM, LRM = "\u200f", "\u200e"


def esc(text):
    """Text from outside (headlines, model output, names) made safe for Telegram's HTML mode."""
    return html.escape(str(text or ""), quote=False)


def rtl(text):
    """Every line starts right-to-left. Without this, a Hebrew line that opens with an English name or a
    number ("Nscale מקפיאה...", "+5.2% היום") is laid out left-to-right and reads scrambled."""
    return "\n".join(RLM + line if line.strip() else line for line in text.split("\n"))


def pct(v):
    """A signed percentage that keeps its sign on the left inside Hebrew text: +5.2%, not %5.2+."""
    return f"{LRM}{v:+.1f}%{LRM}"


def signed(v, digits=None, unit=""):
    """Any signed number for Hebrew text, the sign kept on the left: signed(-32) is -32, signed(1.5, 2, "%") is +1.50%."""
    return f"{LRM}{v:+.{digits}f}{unit}{LRM}" if digits is not None else f"{LRM}{v:+}{unit}{LRM}"


def num(v):
    return f"{LRM}{v:g}{LRM}"


def money_of(currency):
    """How an amount is written for a stock of this currency: 2.08 ₪, $0.25."""
    return lambda v: f"{num(round(v, 2))} ₪" if currency == "ILS" else f"${num(round(v, 2))}"


def say(text):
    """A short plain reply to a command."""
    return send_telegram(rtl(esc(text)))


def send_all(blocks):
    """Each alert stays whole: blocks are packed into as few messages as fit, never cut in the middle. Returns the
    blocks that did not go out, for the next scan: until Dec 23 a moment without a network lost an alert for good."""
    msgs, size = [], 0
    for b in blocks:
        text = rtl(b.strip())
        if len(text) > TG_MAX:
            text = text[:TG_MAX - 1] + "…"
        if not msgs or size + 2 + len(text) > TG_MAX:
            msgs.append([])
            size = -2
        msgs[-1].append((b, text))
        size += 2 + len(text)
    left = []
    for i, m in enumerate(msgs):
        if i >= TG_MAX_MESSAGES or not safe(send_telegram, "\n\n".join(text for _, text in m), default=False):
            left += [b for b, _ in m]
    return left


UNSENT_KEEP, UNSENT_HOURS = 30, 24     # messages Telegram did not take, and for how long they are still worth sending


def late_block(r):
    """A message from an earlier scan that Telegram did not take then, with the hour it belongs to."""
    if r.get("late"):
        return r["text"]
    return r["text"] + f"\n⏳ מ-{parse_iso(r['at']).astimezone(IL):%H:%M}. לא נשלחה בזמן בגלל תקלה בחיבור לטלגרם."


def telegram_state():
    """One word for the site: is the bot working, and if not, what is missing."""
    if not secret("TELEGRAM_TOKEN"):
        return "no-token"
    if TG["status"].startswith(("error", "send-error")):
        return TG["status"]
    return "connected" if tg_chat() else "waiting-start"


@net.boxed(20)
def translate_he(text):
    """Free machine translation into Hebrew, used when no language model translated a headline."""
    text = bare_title(text)
    for en in sorted(NAMES_HE, key=len, reverse=True):
        text = re.sub(r"\b" + re.escape(en) + r"(?:'s)?\b", NAMES_HE[en], text)
    r = requests.get("https://translate.googleapis.com/translate_a/single", timeout=15, headers=UA,
                     params={"client": "gtx", "sl": "en", "tl": "iw", "dt": "t", "q": text})
    if r.status_code != 200:
        return None
    parts = r.json()[0] or []
    out = clean_he("".join(p[0] for p in parts if p and p[0]))
    return out or None


HEB_RE = re.compile(r"[\u0590-\u05ff]")
# letters of other scripts that a model sometimes slips into Hebrew ("להוجא"): Arabic, Cyrillic, CJK
ALIEN_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u0400-\u04ff\u3040-\u30ff\u4e00-\u9fff]+")
# one spelling for each name, whichever the model or the translator chose this time
HE_FIX = [(r"אנווידיה|אנבידיא|אנוידיה|(?<![א-ת])נבידיה", "אנבידיה"),
          (r"אנטרופיק|אנתרופיק'ס", "אנתרופיק"),
          (r"\bקלוד\b", "Claude"), (r"אנסקייל|אן-סקייל", "Nscale"),
          (r"אמודאי|אמודיי|אמודי(?=\s|$)", "אמודיי"),
          (r"קרייטוס|קראטוס", "קרטוס"), (r"פלנטיר|פאלנטיר|פלאנטיר", "פלנטיר"),
          (r"א[יר]?ירווירונמנט|ארווירונמנט|אירווירונמנט|אירו-ויירונמנט", "AeroVironment"),
          (r"אנדוריל|אנדוריאל", "אנדוריל"), (r"קארמן", "קרמן"),
          (r"(?<![א-ת])([ובלהמשכ]{1,2})אד(?:ב|וו)א?נסד מיקרו ד[א-ת']+", r"\1-AMD"), (r"אד(?:ב|וו)א?נסד מיקרו ד[א-ת']+", "AMD"),
          (r"דוגמניות", "מודלים"), (r"\bדגם (?=פנימי|חדש|שפה|בינה|ה-?AI)", "מודל "),
          (r"הפדרל ריזרב", "הפד"), (r"(?<![א-ת])(?:קאתי|קייטי|קאטי) ווד(?![א-ת])", "קתי ווד"), (r"מייקל (?:בורי|בארי)(?![א-ת])", "מייקל ברי"),
          (r"(?<![א-ת])פלמר לאקי", "פאלמר לאקי"), (r"^(?:חברת |מניית )?[^.,:;]{2,40} או ליתר דיוק,? ", ""),      # "Elbit Systems, or rather Xtend ..."
          (r"(?<![א-ת])([ובלמשכה]{0,2})מקקים(?![א-ת])", r"\1מקרים"),        # "two cockroaches prove nothing", in an analysis of Jan 2 2027
          (r"\s+([,.:;!?])", r"\1"), (r"[ \t]{2,}", " ")]


def clean_he(text):
    """Tidy Hebrew from the model or the translator: one spelling per name, no stray foreign letters."""
    if not text:
        return text
    t = ALIEN_RE.sub("", str(text))
    for pat, to in HE_FIX:
        t = re.sub(pat, to, t)
    return t.strip()


def bare_title(title, source=""):
    """A headline without the outlet's name that news searches add at the end ("... - Reuters")."""
    t = str(title or "").strip()
    if source and t.endswith(f" - {source}"):
        t = t[: -len(source) - 3]
    return re.sub(r"\s+[-|–]\s+[A-Z][\w.&' ]{1,30}$", "", t).strip() if not HEB_RE.search(t) else t


def clip(text, n):
    """Cut at a word boundary, with an ellipsis, instead of in the middle of a word."""
    t = str(text or "").strip()
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0].rstrip(",;:-–")
    return cut + "…"


def llm_provider():
    for p in LLM_PROVIDERS:
        if secret(p["env"]) and p["base"]:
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
    fallback = list(DEFAULT_MODELS.get(provider["name"], {}).get(kind, []))
    try:
        r = requests.get(provider["base"] + "/models", timeout=30,
                         headers={"Authorization": "Bearer " + secret(provider["env"])})
        data = r.json().get("data", []) if r.status_code == 200 else []
        if r.status_code != 200:
            LLM["error"] = f"רשימת המודלים: HTTP {r.status_code} {r.text[:120]}"
    except Exception as exc:
        LLM["error"] = f"רשימת המודלים: {exc}"[:200]
        data = []
    ids = [str(m.get("id", "")).split("/")[-1] for m in data]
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
    for m in fallback:          # the "-latest" names as a last resort, even when the list was read
        if m not in out:
            out.append(m)
    return out[:6]


def ask_gemini_native(model, system, user, max_tokens):
    """Gemini's own API, which accepts every kind of Gemini key in the x-goog-api-key header."""
    if model.startswith("gemma"):
        body = {"contents": [{"role": "user", "parts": [{"text": system + "\n\n" + user}]}],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": max_tokens}}
    else:
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": max_tokens,
                                     "responseMimeType": "application/json"}}
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", timeout=120,
                      headers={"x-goog-api-key": secret("GEMINI_API_KEY"), "Content-Type": "application/json"},
                      json=body)
    return r


# Appended to every instruction: the slips that made answers unreadable. In two runs on Dec 18-19, 9 of 58
# answers (about one in six) were thrown away for one of them, among them a double quote inside Hebrew
# text (ארה"ב, מנכ"ל), a comma before a closing bracket and a plus sign on a number.
JSON_RULES = ("\n\nOutput rules: answer with one valid JSON object and nothing else, no code fences. Inside a string "
              "value never write the double-quote character: write Hebrew acronyms with ״ (ארה״ב, מנכ״ל, דו״ח) and "
              "quote names with single quotes. Numbers carry no plus sign (1, not +1). No comma before a closing "
              "bracket. Hebrew text uses Hebrew letters, digits and English names only: no Arabic, Russian or "
              "Chinese letters, and no word left half translated.")
_WS = " \t\r\n"


def _bare_key(s, i):
    """The end of a bare English word at i if a colon follows it (an object key left without quotes), else 0."""
    j = i
    while j < len(s) and s[j].isascii() and (s[j].isalnum() or s[j] == "_"):
        j += 1
    k = j
    while k < len(s) and s[k] in _WS:
        k += 1
    return j if j > i and k < len(s) and s[k] == ":" else 0


def _repair_json(s):
    """Mend the slips a model makes in JSON it writes by hand: a double quote inside a string (Hebrew acronyms
    carry one), a comma before a closing bracket, a plus sign on a number, a raw line break inside a string,
    Python's True/False/None, a key left without its quotes (one whole answer on Dec 22 was written that way
    and lost). A quote ends its string only if what follows could follow a string."""
    out, i, n, in_str, is_value, last = [], 0, len(s), False, False, ""
    while i < n:
        ch = s[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                out.append(s[i:i + 2])
                i += 2
                continue
            if ch == '"':
                j = i + 1
                while j < n and s[j] in _WS:
                    j += 1
                nxt = s[j] if j < n else ""
                ends = nxt in ("", "}", "]") or (nxt == ":" and not is_value)
                if nxt == ",":                      # a comma ends the string only if a new item starts after it
                    k = j + 1
                    while k < n and s[k] in _WS:
                        k += 1
                    ends = k >= n or s[k] in '"{[}]' or bool(_bare_key(s, k))
                if ends:
                    in_str, last = False, '"'
                    out.append(ch)
                else:
                    out.append('\\"')
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                pass
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_str, is_value = True, last == ":"
            out.append(ch)
        elif ch == ",":
            j = i + 1
            while j < n and s[j] in _WS:
                j += 1
            if j < n and s[j] in "}]":
                i += 1                              # a comma before a closing bracket
                continue
            out.append(ch)
            last = ch
        elif ch == "+" and last in (":", "[", ",") and i + 1 < n and s[i + 1].isdigit():
            pass                                    # +1
        elif last in ("{", ",") and ch.isascii() and (ch.isalpha() or ch == "_") and _bare_key(s, i):
            j = _bare_key(s, i)                     # a key written without its quotes: {i:0,relevant:true}
            out.append('"' + s[i:j] + '"')
            i, last = j, '"'
            continue
        elif s.startswith(("True", "False", "None"), i) and last in (":", "[", ","):
            word = "True" if s.startswith("True", i) else "False" if s.startswith("False", i) else "None"
            out.append({"True": "true", "False": "false", "None": "null"}[word])
            i += len(word)
            last = "e"
            continue
        else:
            out.append(ch)
            if ch not in _WS:
                last = ch
        i += 1
    return "".join(out)


def _salvage_items(s):
    """When part of an answer is beyond repair (one broken item, or the answer was cut off), keep the items that
    are whole: each object of the "items" list read on its own."""
    m = re.search(r'"items"\s*:\s*\[', s)
    if not m:
        return None
    items, depth, start = [], 0, None
    for i in range(m.end(), len(s)):
        ch = s[i]
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0:
                for text in (s[start:i + 1], _repair_json(s[start:i + 1])):
                    try:
                        obj = json.loads(text)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(obj, dict):
                        items.append(obj)
                    break
        elif ch == "]" and depth == 0:
            break
    return items or None


def _close_truncated(s):
    """An answer cut off in the middle (the length limit ran out): keep what was whole. Cuts back to the last
    comma that stood outside a string and closes the brackets that were open there."""
    stack, in_str, esc, cuts = [], False, False, []
    for i, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
        elif ch == ",":
            cuts.append((i, "".join(reversed(stack))))
    if not (in_str or stack):
        return None                       # it was not cut off: whatever is wrong with it, this is not the cure
    for i, closers in reversed(cuts[-40:]):
        try:
            got = json.loads(s[:i] + closers)
        except json.JSONDecodeError:
            continue
        if isinstance(got, dict) and got:
            return got
    return None


def parse_model_json(text):
    """The JSON object in a model's answer, mended where it can be. Returns (object, how): how is "" for a clean
    answer, "mended" when slips were repaired, "partial" when only the whole items could be kept."""
    s = re.sub(r"\s*```\s*$", "", re.sub(r"^\s*```[a-zA-Z]*\s*", "", text or ""))
    a, b = s.find("{"), s.rfind("}")
    if a < 0:
        raise ValueError("no JSON object in the answer")
    body = s[a:b + 1] if b > a else s[a:]
    try:
        return json.loads(body), ""
    except json.JSONDecodeError as first:
        fixed = _repair_json(body)
        try:
            return json.loads(fixed), "mended"
        except json.JSONDecodeError:
            items = _salvage_items(_repair_json(s[a:])) or _salvage_items(s[a:])
            if items:
                return {"items": items}, "partial"
            cut = _close_truncated(s[a:])
            if cut:
                return cut, "partial"
            raise first


# The provider answered "overloaded" (or not at all) for every model in one round: nobody is asked again in
# this scan. On Dec 21, between 17:00 and 19:00, 54 such answers were collected by going round the six models
# again for every caller, and one scan took 328 seconds of a 300-second cycle.
OUTAGE = {"on": False}
# A model that answered "overloaded" (or not at all) is asked last for the rest of the scan. Every call used to
# start again from the top of the list: on Dec 22 at 01:46 one scan collected four such answers from the same
# first model before each call moved on to the next.
BUSY = set()
SILENT = {}             # a model that let a whole minute and more pass without an answer, and when: asked last for SILENT_MIN minutes, over the scans. On the
SILENT_MIN = 30         # morning of Jan 2 2027 the two best took 90 seconds each in every scan, and one analysis came out of a scan instead of three
# The "strong" models think before they answer and the thinking is counted in the answer's length limit: a
# search-terms answer limited to 500 was cut after fifty characters four times in one night. They get this
# much room on top of what the caller asked for.
THINK_ROOM = 3000


USE = {}                  # today, per model: [answered, overloaded or silent, "day's allowance used up", "too fast"]


LIMITS = {}          # per model: the daily limit it named when it refused, and which quota that was ("modelLimits" in the state)


def quota_named(text):
    """The daily limit named in a refusal: (how many a day, the quota's name), or None. Only these two are kept: the
    rest of the answer may say whose key it is, and the state is public."""
    try:
        data = json.loads(text)
        for d in (data[0] if isinstance(data, list) else data)["error"].get("details", []):
            for v in d.get("violations") or []:
                if "perday" in str(v.get("quotaId", "")).lower() and str(v.get("quotaValue", "")).isdigit():
                    return int(v["quotaValue"]), str(v["quotaId"])[:80]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    m = re.search(r"\blimit: (\d+)", text)
    return (int(m.group(1)), "") if m else None


def count_use(model, what):
    USE.setdefault(model, [0, 0, 0, 0])[what] += 1


def quota_day(now):
    """The day by which Google counts the free calls: it begins at midnight in California, which is 10:00 here. Until Jan 2 2027 a model whose day was
    used up in the morning was left out until midnight in Israel, and the summaries of 13:00, 17:00 and 22:00 were written by a lesser one."""
    return now.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()


def still_silent(silent, now):
    return {m: at for m, at in (silent or {}).items() if timedelta(0) <= now - parse_iso(at) < timedelta(minutes=SILENT_MIN)}


def waited(fn):
    """Adds the time of a question to CLOCK["model"]. The morning's analyses make a scan last four minutes while every source answers at once; on
    Jan 2 2027 such a scan was written down as a slow one, two in a row would have sent the bot to another machine, and four to the owner."""
    @functools.wraps(fn)
    def asked(*args, **kw):
        began = time.monotonic()
        try:
            return fn(*args, **kw)
        finally:
            CLOCK["model"] = CLOCK.get("model", 0.0) + time.monotonic() - began
    return asked


@waited
def ask_model(kind, system, user, max_tokens=3000, models=6):
    """One chat request to the configured provider. Returns parsed JSON, or None when unavailable.
    models: how many are asked, one after the other, when they do not answer."""
    provider = llm_provider()
    if not provider or LLM.get("exhausted") or LLM.get("badKey"):
        return None
    if BUDGET["used"] >= MODEL_DAILY_CAP or OUTAGE["on"]:
        return None                     # stay inside the free daily allowance; no asking during an outage
    if CLOCK["start"] and time.monotonic() - CLOCK["start"] > MODEL_SECONDS:
        return None
    if LLM.get("provider") != provider["name"] or not LLM.get(kind):
        LLM["provider"] = provider["name"]
        LLM[kind] = safe(choose_models, provider, kind, default=[]) or []
        print(f"[info] {provider['name']} models for {kind}: {LLM[kind]}")
    if not LLM[kind]:
        return None
    system = system + JSON_RULES
    if kind == THESIS_MODELS:
        max_tokens += THINK_ROOM
    tried = busy = 0
    for model in sorted(LLM[kind], key=lambda m: m in BUSY)[:models]:      # stable: the usual order, busy ones last
        tried += 1
        for attempt in (1, 2):
            r = None
            try:
                native = provider["name"] == "Gemini" and (LLM.get("native") or model.startswith("gemma"))
                if native:
                    r = ask_gemini_native(model, system, user, max_tokens)
                else:
                    # JSON mode makes the provider itself keep the answer well-formed. A model that refuses
                    # the setting (HTTP 400) is asked again without it, and remembered for the rest of the run.
                    plain = LLM.setdefault("plainJson", [])
                    body = {"model": model, "temperature": 0.1, "max_tokens": max_tokens,
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
                    post = lambda payload: requests.post(
                        provider["base"] + "/chat/completions", timeout=90 if kind == THESIS_MODELS else 60, json=payload,
                        headers={"Authorization": "Bearer " + secret(provider["env"]), "Content-Type": "application/json"})
                    if model in plain:
                        r = post(body)
                    else:
                        r = post(dict(body, response_format={"type": "json_object"}))
                        if r.status_code == 400 and "api key" not in r.text.lower():
                            plain.append(model)
                            print(f"[info] model {model} refused JSON mode (HTTP 400): asking without it")
                            r = post(body)
                    if (r.status_code in (400, 401, 403) and provider["name"] == "Gemini"
                            and "api key" in r.text.lower()):
                        LLM["native"] = True       # this key works only through Gemini's own API: use that from now on
                        native = True
                        r = ask_gemini_native(model, system, user, max_tokens)
                if r.status_code == 429 and ("per day" in r.text.lower() or "perday" in r.text.lower()):
                    LLM[kind] = [m for m in LLM[kind] if m != model]   # this model's free day is used up
                    count_use(model, 2)
                    named = quota_named(r.text)
                    if named:
                        LIMITS[model] = {"n": named[0], "id": named[1], "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")}
                    print(f"[info] model {model}: the day's free allowance is used up ({named})")     # until Dec 23 this left no trace
                    LLM["error"] = f"{model}: המכסה היומית החינמית נגמרה, עוברים למודל הבא."
                    if not LLM[kind]:
                        LLM["exhausted"] = True
                        LLM["error"] = "המכסה היומית החינמית של כל המודלים נגמרה. עד מחר הסיווג לפי מילות מפתח."
                        return None
                    break
                if r.status_code == 429 and attempt == 1 and time.monotonic() - CLOCK["start"] < MODEL_SECONDS - 20:
                    count_use(model, 3)
                    time.sleep(10)            # per-minute limit: wait once, then move on
                    continue
                if r.status_code != 200:
                    busy += r.status_code >= 500
                    if r.status_code >= 500:
                        BUSY.add(model)
                        count_use(model, 1)
                    print(f"[warn] model {model}: HTTP {r.status_code} {r.text[:200]!r}")
                    try:
                        msg = (r.json()[0] if isinstance(r.json(), list) else r.json()).get("error", {}).get("message", "")
                    except Exception:
                        msg = r.text[:120]
                    LLM["error"] = f"{model}: HTTP {r.status_code} {msg}"[:200]
                    if "api key" in r.text.lower():    # the key itself is refused: no other model will do better
                        LLM["error"] = "המפתח נדחה: " + msg[:120]
                        LLM["badKey"] = True
                        return None
                    if r.status_code in (400, 404):    # this name does not exist (any more): drop it for today
                        LLM[kind] = [m for m in LLM[kind] if m != model]
                    break
                if native:
                    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                else:
                    text = r.json()["choices"][0]["message"]["content"]
                got, how = parse_model_json(text)
                if how:
                    LLM["mended"] = LLM.get("mended", 0) + 1
                    print(f"[info] model {model}: answer {how}"
                          + (f" ({len(got.get('items') or [])} whole items kept)" if how == "partial" and "items" in got else ""))
                BUDGET["used"] += 1              # only answered calls count against the day's allowance
                count_use(model, 0)
                LLM["ok"], LLM["model"] = datetime.now(timezone.utc).isoformat(timespec="seconds"), model
                LLM.pop("error", None)
                BUSY.discard(model)
                SILENT.pop(model, None)
                return got
            except Exception as exc:
                body = f" | body={r.text[:200]!r}" if r is not None else ""
                busy += isinstance(exc, requests.RequestException)      # no answer at all counts as overloaded
                if isinstance(exc, requests.RequestException):
                    BUSY.add(model)
                    count_use(model, 1)
                if isinstance(exc, requests.Timeout):
                    SILENT[model] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if isinstance(exc, json.JSONDecodeError):      # show the place the answer broke, not the envelope
                    try:
                        why = r.json()["choices"][0].get("finish_reason")
                    except Exception:
                        why = None
                    body = f" | finish={why} | near={exc.doc[max(0, exc.pos - 90):exc.pos + 40]!r}"
                print(f"[warn] model {model}: {exc}{body}")
                LLM["error"] = f"{model}: {exc}"[:200]
                break
    if tried and busy == tried:
        OUTAGE["on"] = True
        print(f"[warn] every model is overloaded or silent ({tried}): no more model calls in this scan")
    return None


BUDGET = {"used": 0}   # model calls made today, kept in data.json between runs


CLASSIFY_SYSTEM = """You classify financial news headlines for a personal stock watchlist. Headlines are in Hebrew or English.
For every item decide how the news is likely to affect that company's share price. Think about what actually happened, not about which words appear: a denial, a cancelled deal, a rumor, or bad news phrased politely must be read correctly.
Return only JSON: {"items":[{"i":<index>,"relevant":<true|false>,"type":<one of: earnings, deal, contract, legal, dilution, dividend, analyst, management, statement, ipo, product, macro, geopolitics, other>,"dir":<1 up, -1 down, 0 unclear or neutral>,"weight":<1-5>,"he":<the headline translated into natural Hebrew; if it is already Hebrew, copy it>,"why":<1-2 short Hebrew sentences: what happened and why it matters for this company's business>,"effect":<1 short Hebrew sentence: the likely effect on the share price and what it depends on>,"size":<expected price effect: 0 none, 1 small under 1%, 2 medium 1-3%, 3 large over 3%>,"horizon":<"days", "weeks" or "months": when the effect is likely to show>,"kind":<"fact" a new event, decision or number | "plan" something announced for the future | "opinion" analysis, a forecast, a recommendation or commentary | "move" a report or explanation of a share-price move that already happened | "recap" old news repeated or summarised>,"subject":<2 the company is the main subject, 1 one of several, 0 only mentioned>,"again":<1 | 0, see already_told>,"effects":{"banks":<-1|0|1>,"ai":<-1|0|1>,"defense":<-1|0|1>,"tech":<-1|0|1>,"chips":<-1|0|1>,"aviation":<-1|0|1>}}]}
Rules:
- relevant=false when the headline is not really about this company (a person with the same name, another firm), is a duplicate rewording of general chatter, or has no bearing on its value. For company "macro", relevant=true only for real events that move markets: central bank decisions, inflation data, war or ceasefire, export rules, large government budgets.
- weight is materiality relative to company size: 1 routine mention, 2 minor, 3 meaningful, 4 major (large contract, results far from expectations, IPO date or price set), 5 exceptional.
- For company "macro" a war is weighed by its turns. Israel joins it or is attacked, a front opens, a ceasefire begins or breaks: 4; a war begins or ends: 5. One more day of fighting like those before it, a threat or a talk about it is 2, and an article on what it does to prices is 2 or 3. In "effect" name no direction for the local market or for the banks because of a war: say what it depends on.
- A dividend declared or approved is type "dividend", dir 0. Weigh it by its share of marketCap: under 1% is 1, about 1-3% is 2, 3% or more is 4. The price drops by it on the ex-dividend day, which is no loss.
- Results that only match expectations are weight 2 even if called a record. An acquisition is not automatically positive for the buyer: an expensive or debt-funded one is 0 or -1.
- type "statement" is a public statement by the company's CEO, founder, chair or controlling shareholder: a post on X, an essay, an interview, testimony. Read what was actually said. A leader calling to slow, pause or restrict the company's own industry, warning about demand, hinting at dilution or a sale of shares, or changing strategy is weight 3 or more, and usually -1 even when it sounds responsible, because it lowers growth expectations. Routine promotional remarks are weight 1.
- For private or pre-IPO companies dir describes the effect on the company's value and IPO prospects.
- "effects" is required only for company "macro": the likely direction for each sector. Example: an interest-rate cut is -1 for banks (narrower margins) and 1 for ai, tech and chips; a security escalation in Israel is 1 for defense, -1 for aviation and 0 for banks, unless the headline itself says how the banks are hit.
- "why" and "effect" must be specific to this company and this news, in plain Hebrew a non-expert understands. Name company names in their usual form.
- An item may carry "snippet" (the article's opening lines) and "marketCap" (the company's market value). Use both. Judge weight and size against marketCap: a $50 million contract is 4 for a $1 billion company and 1 for a $200 billion one.
- kind matters as much as dir. "X shares jump after...", "Why X stock is falling today", "X hits record high": the price already moved, so kind is "move" (dir is the direction of the cause). A price target, a rating, a "should you buy" piece, a prediction: "opinion". A weekly summary or a story from days ago told again: "recap". Only something that newly happened or was newly disclosed is "fact".
- subject: 2 only when the headline is about this company itself; 1 when it shares the headline with others (a sector story, a list); 0 when it is merely mentioned.
- An item may carry "already_told": the headlines about this company the reader was already alerted to in the last three days. The list holds for every item of that company here. again is 1 when the headline brings no new event beyond that list: the same deal, contract, ruling or decision reported again or in other words, the same people repeating the same position, or reactions and commentary on it. again is 0 when something new happened: a decision after a call for one, an approval after a proposal, another contract, a new number, a different subject. When unsure, 0.
- An item with "about": "sector" was found by the name of the company's sector, not by its own. It is relevant when it bears on that sector's shares in the company's own market (a tax or a rule for all the banks, the regulator's decision, the sector's index rising or falling), and then subject is 1; about a single other company, or about the sector in another country, it is not relevant.
- A law firm advertising for clients ("investor alert", "class action deadline", "investigation on behalf of shareholders") is not news about the company: relevant false.
- Never invent facts beyond the headline and the snippet.
Hebrew style for "he", "why" and "effect":
- "he" is a headline as an Israeli financial newspaper (Globes, Calcalist, TheMarker) would write it: short, natural
  word order, active verbs, no word-for-word translation, no added facts. Drop the outlet's name and clickbait
  ("Here's why", "Prediction:", "(Hint: ...)") and say what is actually claimed.
- Use these spellings: {glossary}. Product and model names stay in English (Claude, Mythos, Gemini, F-35, RATTLER).
- And these words: {terms}.
  Tickers stay as they are (AMD, KTOS). Translate CEO as מנכ"ל, Fed as הפד, AI model as מודל (never דגם),
  data center as מרכז נתונים, guidance as תחזית, analyst price target as מחיר יעד, chip as שבב (never שנאי, a transformer),
  awarded a contract as זכתה בחוזה, lock-up expiry as תום תקופת החסימה של המניות, AI inference as הסקה, a boom as פריחה, a worker who was
  paid off as עובד שקיבל שוחד, shares shed $5 billion as המניה איבדה 5 מיליארד דולר משווייה, a fraud-detection vendor as ספקית לאיתור הונאות.
- An idiom is translated by what it means, not by its words: "lifts the lid on" is חושף, "on the line" is בסכנה.
- companyHe is the company's name in Hebrew text. When "he", "why" or "effect" name the company, write it so (a short
  form is fine), and never the name of another company in its place.
- Write only Hebrew letters, digits and these English names; never Arabic, Russian or other scripts.
- Full sentences that end with a period; no sentence cut off in the middle."""
GLOSSARY = ", ".join(
    f"{en} = {he}" for en, he in {"Anthropic": "אנתרופיק", "Nvidia": "אנבידיה", "Palantir": "פלנטיר", "Kratos": "קרטוס",
                                  "Elbit Systems": "אלביט מערכות", "Israel Aerospace Industries": "התעשייה האווירית",
                                  "Rafael": "רפאל", "El Al": "אל על", "Bank Hapoalim": "בנק הפועלים",
                                  "Anduril": "אנדוריל", "Dario Amodei": "דריו אמודיי", "Jensen Huang": "ג'נסן הואנג",
                                  "AeroVironment": "AeroVironment", "Nscale": "Nscale", "OpenAI": "OpenAI"}.items())
# What the reader wrote in several ways, or wrongly: on Dec 20 2026 to Jan 2 2027 Burry was בורי, ברי and בארי, demand for counter-drone systems
# was "for drones against hostile tools", inference was "the removal of loads", a bull case "the thesis of the ox" and a boom "mud" (בוץ)
TERMS = ", ".join(f"{en} = {he}" for en, he in {
    "Michael Burry": "מייקל ברי", "Cathie Wood": "קתי ווד", "Palmer Luckey": "פאלמר לאקי", "Elon Musk": "אילון מאסק", "Sam Altman": "סם אלטמן",
    "counter-drone": "נגד רחפנים", "AI inference": "הרצת מודלי בינה מלאכותית", "bull case": "תרחיש אופטימי", "bear case": "תרחיש פסימי",
    "boom": "פריחה", "lock-up expiry": "סיום תקופת החסימה של המניות", "testimony": "עדות"}.items())
CLASSIFY_SYSTEM = CLASSIFY_SYSTEM.replace("{glossary}", GLOSSARY).replace("{terms}", TERMS)

THESIS_SYSTEM = """You write a reasoned investment thesis for one company, for a private investor's personal tracker. Write in Hebrew. This is analysis, not advice: never tell the reader to buy or sell.
Use the facts supplied (status, key figures, price statistics, classified headlines, sentiment, forecast track record) together with your general knowledge of the company's business. The supplied facts are newer than your knowledge and override it. Do not invent numbers or events; if the material is thin, say so.
The headlines come in four lists, each from the newest to the oldest, with the hour in Israel for the last two weeks: turns, reports that may tell how a matter ended, was reversed or was completed; own_recent, the company's own of the last two weeks; own_earlier, its own weighty ones of the months before; general, news on the economy and the world that touches its sector.
- Write how things stand today. On one matter the newest report of a step in it is its state, and replaces every older one, also when the older ones are weightier or more numerous. When a chief left and came back, he is the chief. When a strike was threatened and the threat was lifted, there is no threat. When a bill passed and became law, it is law.
- A step told in turns settles its matter until a later headline reports a new step. A market wrap, a commentary or a mention in passing that still speaks of the earlier state, even hours later, is no new step.
- An ended matter may appear as something that happened, never as a risk that stands nor as a thing to watch.
- Build the analysis on the company's own events, with their sums and months: results, orders, the order backlog, payouts, management. When its last two weeks were quiet, say so in a few words and rest on own_earlier. Never write that the company reported nothing lately when own_earlier holds its reports.
- Use a general item only when you can say how it reaches this company's own sales, costs or financing. A chip-export rule says nothing about a maker of fuzes. With no such link, leave general news out.
- key_figures: work in the ones that matter for the case (market value, profit multiple, analysts' target, the distance from the year's high, the next results date). last_report in them is the company's last published quarter as Yahoo Finance has it: take growth, margin, cash and debt from there rather than from a headline, and say which quarter. price_stats are net of dividends: a dividend lowers the price on its ex-dividend day and is no loss. dividends lists the latest payouts, in percent of the price.
- price_stats stand at the end of the day named in as_of. A headline that came after it is not in the price yet: never write that the share rose or fell on it.
- coming: dated events ahead, from official calendars and the company's prospectus. One that matters to this company belongs in watch, with its date and size, the nearest first.
- Every point must be one that would be wrong or odd for another company in the sector. "Benefits from high demand", "exposed to volatility" or "future contracts will tell" say nothing.
- Use these spellings: {glossary}. Any other foreign company, product or agency keeps its name in Latin letters (SpaceX, Samsung, Google, SEC), never spelled out in Hebrew ones. How a thing came about is part of the fact: a law that passed without the president's signature was not signed.
- score: how far the facts lean beyond what the price already holds. News the market has known for weeks is in the price, and a list of good news alone is no reason for a high score. Most companies belong between -30 and 30; above 50 or below -50 only when results, orders and value tell one story and nothing weighty speaks against it.
Reason like an analyst: what the company did recently, what that shows about its direction, what the price already reflects, and what could break the story. Weigh second-order effects (how a deal is financed, when contract revenue arrives, what a rate change does to margins and to credit losses).
First settle the state of things: for each matter that changed along the way (the head of the company, a deal, a dispute, a law, a probe), one line with how it stands by its newest headline and that headline's date. The rest must agree with these lines.
Return only JSON: {"now":[<up to 6 such lines>],"score":<-100..100, overall lean>,"summary":<3-5 sentences>,"bull":[<2-4 specific points>],"bear":[<2-4 specific points>],"watch":[<2-4 concrete things that would change the view>]}""".replace("{glossary}", GLOSSARY)


THESIS_WAR = """- war: fighting with Iran broke out{after}. Say so in one sentence of the summary, together with where it reaches this company's own business (flights and bookings, orders and deliveries, staff called up, credit losses). Where it reaches is a fact only when a headline tells it, otherwise an open question: this holds in bull and bear too, and "demand will rise" or "orders will grow" because of the fighting is a guess like any other. {price}The war by itself is no reason for a high or a low score.
"""
THESIS_WAR_TRADED = THESIS_WAR.format(after=" after this share's last close", price="The share has not traded since, so price_stats are from before it: say that too, and never forecast what the price will do. What the share did in earlier rounds with Iran is shown beside the analysis, counted from the prices: leave it out. ")
THESIS_WAR_PRIVATE = THESIS_WAR.format(after="", price="")


READ_IDS = set()     # headlines the model read in this run (kept or judged irrelevant)
TOLD = {}            # per company: the headlines already alerted in the last three days (notify.told_titles)


READ_IDLE_MIN = 45
WAIT_HOURS = 24           # a headline the reader has not got to waits this long for a call, then is given up
KEYWORD_AFTER_MIN = 60    # with the reader silent for so long, an unread headline is stored on its keyword alone
SECOND_TRY_MIN = 4        # one that rings on its keyword waits a scan for the reader, no more
WAIT_MAX = 300            # headlines waiting at most; beyond it the least promising are given up


def read_with_queue(new_events, waiting, stocks_by_id, now, feed_ids=(), known=None):
    """Read the new headlines together with the ones still waiting from earlier scans, best first. Until Dec 19
    a headline with no keyword match that the model did not get to in its own scan was dropped for good, so a
    burst of news at a busy hour was mostly lost; now it waits for a later call. Headlines from the feeds read
    whole (feed_ids) are offered again by their own source, so they do not wait here. known: the stored items,
    so a headline repeating a story already read waits behind the ones that tell something new.
    Until Dec 23 only headlines without a keyword from the lesser press waited. The leading press (quality 0.9 and up)
    and every keyword match that the reader did not get to in their own scan were stored on the keyword at once, and
    since alerts are made of a scan's new headlines, nothing the reader found in them later could ring: Reuters had
    the report on Anthropic's agents at 21:20 on Dec 22, and the owner heard of it at 11:15 the next day from a
    smaller site. Now they wait as well, unless they repeat a story already read, for as long as there is a reader to
    wait for. What rings on its keyword is read at once, whatever the pace, and waits one scan when no model answered:
    on Dec 31 two reports of a lawsuit rang unread in the free translator's Hebrew ("the worker completed his studies"
    for "paid off"), and the reader had given the same story a 2 all night.
    Returns (events to keep, headlines still waiting, counts): counts has read (read now), kept (of them, found
    relevant), lost (given up unread, a new story) and lostRep (given up unread, a repeat of a story)."""
    can_wait = llm_ready() and not LLM.get("exhausted") and not LLM.get("badKey")
    fresh, gone = [], []
    for e in (e for e in waiting or [] if not NOT_NEWS_RE.search(e.get("title") or "")):       # queued before the pattern knew them
        ok = (now - parse_iso(e.get("foundAt") or e["at"]) < timedelta(hours=WAIT_HOURS)
              and (e["stockId"] in stocks_by_id or e["stockId"] == "macro"))      # its stock may have left the list
        (fresh if ok else gone).append(e)
    have = {e["id"] for e in new_events}
    cands = mark_repeats(list(new_events) + [e for e in fresh if e["id"] not in have], known, stocks_by_id)
    age = lambda e: (now - parse_iso(e.get("foundAt") or iso(now))).total_seconds() / 60
    waits = lambda e: can_wait and not e.get("rep") and (age(e) < SECOND_TRY_MIN if e.get("important") else
                                                         age(e) < KEYWORD_AFTER_MIN or not reader_idle(minutes=KEYWORD_AFTER_MIN))
    # the leading press and a keyword are read at once; a few others wait for company, so that the calls last the day
    ripe = lambda new: len(new) >= READ_FEW or any(e.get("quality", 0) >= 0.9 or not e.get("norule") or age(e) >= READ_SOON_MIN for e in new)
    kept = refine_with_model(cands, stocks_by_id, waits=waits, ripe=ripe)
    kept_ids = {e["id"] for e in kept}
    for e in kept:                       # minutes from finding to reading, for the record
        if e["id"] in READ_IDS and age(e) >= 1:
            e["lag"] = int(age(e))
    left = [e for e in cands if e["id"] not in READ_IDS and e["id"] not in kept_ids
            and (e["id"] not in feed_ids or not e.get("norule"))]      # a feed brings again what matched a name only
    left = reading_order(left, stocks_by_id) if can_wait else []
    gone += ([] if can_wait else [e for e in cands if e["id"] not in READ_IDS and e["id"] not in kept_ids
                                  and e["id"] not in feed_ids]) + left[WAIT_MAX:]
    return kept, left[:WAIT_MAX], {"read": sum(e["id"] in READ_IDS for e in cands),
                                   "kept": sum(e["id"] in READ_IDS for e in kept),
                                   "lost": sum(not e.get("rep") for e in gone), "lostRep": sum(bool(e.get("rep")) for e in gone)}




def reader_idle(now=None, minutes=READ_IDLE_MIN):
    """Has the model answered nothing for so many minutes?"""
    try:
        last = datetime.fromisoformat(LLM.get("readAt") or LLM["ok"])       # the reader's own last answer, not a summary's or the second look's
    except (KeyError, TypeError, ValueError):
        return True
    return (now or datetime.now(timezone.utc)) - last >= timedelta(minutes=minutes)


def worth(e):
    """How promising an unread headline is: a keyword rule found it weighty, a better source, newer."""
    return (not e.get("norule") and e.get("weight", 1) >= 3, e.get("quality", 0), e.get("at", ""))


def same_story(w1, w2):
    """Two headlines' meaningful words overlap enough to be one story (the rule group_stories uses)."""
    common = len(w1 & w2)
    return common >= 2 and common / len(w1 | w2) >= 0.2


def own_words(st):
    """Every word a company is called by, in lower case: they say nothing about what a headline on it reports."""
    names_ = [(st or {}).get("name") or "", (st or {}).get("nameEn") or ""] + list((st or {}).get("match") or [])
    return {w for n in names_ for w in re.findall(r"[a-z0-9&]+", str(n).lower())}


def story_words(e, stocks_by_id):
    """A headline's meaningful words, without the company's own names."""
    st = stocks_by_id.get(e["stockId"]) or {}
    drop = set()
    for n in [st.get("name") or "", st.get("nameEn") or ""] + list(st.get("match") or []):
        drop |= set(str(n).lower().split())
    return words(e["title"], drop)


def told_before(e, stored, stocks_by_id):
    """Did the bot already hold this story when the headline turned up? True when a stored item on the same
    stock, found earlier and published within three days of it, tells the same story."""
    w = story_words(e, stocks_by_id)
    if not w:
        return False
    at, found = parse_iso(e["at"]), parse_iso(e.get("foundAt") or e["at"])
    for o in stored:
        if o["stockId"] != e["stockId"] or o["id"] == e["id"] or not o.get("foundAt"):
            continue
        if parse_iso(o["foundAt"]) < found and abs((parse_iso(o["at"]) - at).total_seconds()) <= 72 * 3600 \
                and same_story(w, story_words(o, stocks_by_id)):
            return True
    return False


def mend_move_keys(alerted, unexplained, sid, bar_day):
    """Stored sharp-move keys from before they were kept per bar (see the alert in run()): one dated after the
    stock's last bar is a midnight repeat of that bar. Bring the alert's key back to the bar, and take the
    repeat's record out of the way of the coming session."""
    if alerted.get(sid, "") > bar_day:
        alerted[sid] = bar_day
    for u in unexplained:
        if u["stockId"] == sid and "bar" not in u and u["id"][-10:] > bar_day:
            u["id"] += "-rep"
            u.setdefault("explainedBy", "repeat of the bar before")


# Words that say why, inside a headline that reports a price move ("falls 2.4% on China chip curbs").
CAUSE_RE = re.compile(r"\b(?:after|as|amid|following|because|due to|thanks to|over|behind|spark(?:s|ed)?|sends?|sent|lifts?|boosts?|"
                      r"drags?|weighs?)\b|\bon (?!(?:mon|tues|wednes|thurs|fri|satur|sun)day|first day|heavy|volume|wall street)"
                      r"|על רקע|בעקבות|לאחר|אחרי ש|בשל|עקב|בגלל|בזכות|בצל", re.I)


SHARES_RE = r"(?:\b(?:stock|shares?)\b(?: price)?|מני(?:ית|ות|יה)\b)[^.;:?]{0,25}?"
FELL_RE = re.compile(SHARES_RE + r"(?:\b(?:slip\w*|falls?|fell|drop\w*|plunge\w*|sinks?|sank|slides?|slid|tumbl\w*|slump\w*|crash\w*)\b|צונח|צנח|יורד|ירד|נופל|נפל|צולל|צלל|נחלש)", re.I)
ROSE_RE = re.compile(SHARES_RE + r"(?:\b(?:ris(?:e|es)|rose|jump\w*|soar\w*|surg\w*|gains?|gained|climb\w*|rall(?:y|ies|ied)|rocket\w*)\b|מזנק|זינק|עול[הו]|עלת?[הו]|מטפס|טיפס|מתחזק)", re.I)


def says_move(title):
    """Which way the title says the shares went: 1, -1, or 0 when it does not say or says both."""
    return bool(ROSE_RE.search(title)) - bool(FELL_RE.search(title))


def explains(e, mv):
    """Can this item be the reason for a sharp move? It has to be weighty, not point the other way, and be
    published between the close the move is measured from (two hours earlier at most: before that it was in that
    price already) and a day after the move was seen (the search for a reason goes on for two days, and a new story
    of the second day is not the reason for the first). Until Dec 22 any weighty item counted: a fall of 3.2% was
    "explained" by an article about a new market for the company's drone."""
    seen = parse_iso(mv["at"])
    start = parse_iso(mv["from"]) - timedelta(hours=2) if mv.get("from") else seen - timedelta(hours=36)
    # of a whole sector it is enough that it moved so: "the banks jump ahead of the rate decision" (Jan 1 2027) says why one of them did
    whole = bool(e.get("sect")) and e.get("kind") in ("move", "fact") and (e.get("dir") or 0) * mv["changePct"] > 0
    if e.get("kind") == "move" and not whole and not CAUSE_RE.search(e.get("title") or ""):
        return False                     # "AMD falls 4.2% premarket" is the move told again, not its reason
    if not e.get("dir") and says_move(e.get("title") or "") * mv["changePct"] < 0:
        return False                     # on Dec 23 a rise of 8% was "explained" by "Anthropic Shares Slip Below IPO Price"
    return (e.get("weight", 1) >= (2 if whole else 3) and (e.get("dir") or 0) * mv["changePct"] >= 0
            and start <= parse_iso(e["at"]) <= seen + timedelta(hours=24))


RESULTS_FRESH = 5         # days after a company published figures in which they are news
RESULTS_MARGIN = 7        # new ones may come this many days before the shortest gap it ever left between two results
CHIEF_LATE_HOURS, CHIEF_DAYS = 12, 90     # a change at the head: found this late, and one was filed in these days before
CHIEF_RE = re.compile(r"\b(?:resign\w*|step(?:s|ped|ping)? (?:down|aside)|oust\w*|(?:is|be|are) out (?:at|as)|exits?|fired|dismiss\w*|depart\w*|"
                      r"successor|interim|reinstat\w*|returns? as|replac\w*|appoint\w*|names? \w+(?: \w+)? (?:as )?(?:ceo|chief))\b|"
                      r"מתפטר|התפטר|פורש|פרש|הודח|פוטר|מונה|מינתה|מחליף|חוזר לתפקיד", re.I)
# "After Jensen Huang's Resignation, the banquet becomes a thing of the past": the change is the background, not the news
CHIEF_AFTER_RE = re.compile(r"^\W*(?:after|since|following|in the wake of|weeks after|months after)\b[^.;:|,]{0,45}?\b(?:resignation|resigning|ouster|exit|departure)\b", re.I)
REDATED_DAYS = 3          # the same headline, first seen with a date this much earlier, is an old article under a new date
REDATED_LONG = 60         # letters in a headline on a price move, for the same one to be no coincidence ("Why Nvidia stock fell today" is)
NEW_FIGURES_RE = re.compile(r"\b(?:cuts?|cutting|lowers?|lowered|slash\w*|trims?|raises?|raised|hikes?|lifts?|boosts?|withdr[ae]w\w*|suspends?|warns?|"
                            r"warning|preliminary|pre-?announce\w*|restat\w*|delay\w*|late)\b|\b(?:says|estimates)\W*$|מוריד|הוריד|מעל[הת]|העל[הת]|אזהר|מזהיר|מקדמי", re.I)
IPO_SELF_RE = re.compile(r"\b(?:prices?|priced|pricing|sets?|announces?|upsizes?|files?|filed|launch(?:es)?)\b[^.;|]{0,40}\bIPO\b|"
                         r"\bdebut(?:s|ed)?\b|\bpre-IPO\b|\bIPO (?:filing|prospectus|registration)\b|\bS-1\b|\bprospectus\b|\bfiles? to go public\b|תשקיף", re.I)
IPO_LATER_RE = re.compile(r"lock-?up|unlock|secondary|follow-on|nasdaq[- ]100|futures|חסומ|מדד", re.I)
# An article written before the company was listed, by its own words: "Anthropic Hits $16.8B Revenue Ahead Of Planned Holiday Listing"
# rang on Jan 1 2027, six weeks after the listing. Not "before" and "pre-IPO": what the SEC asked before it came out on Dec 30.
AHEAD_IPO_RE = re.compile(r"\bahead of (?:[\w$.'’-]+ ){0,4}?(IPOs?|listing|debut|public offering)\b", re.I)
EYES_IPO_RE = re.compile(r"\b(?:prepar(?:es|ing) for|eyes|eyeing|nears|readies|seeks|weighs|considers|plans(?: for)?|set for) (?:(?!since|after|as)[\w$.'’-]+ ){0,3}?IPO\b", re.I)
STILL_PRIVATE_RE = re.compile(r"\b(?:openai|spacex|xai|databricks|stripe|cerebras|mistral|perplexity|revolut|deepseek|bytedance)\b", re.I)
RES_V = 2                 # of filing_dates: a study made by an older one is made again
FIGURES = ("10-Q", "10-K", "20-F", "6-K")            # with an 8-K on results (item 2.02), the filings that publish figures


def filing_dates(sec):
    """{ticker: {"last": when it last filed figures, "due": from when new ones may come, "listed": the day its shares
    were first sold, "chiefs": when it last filed a change at its head (8-K, item 5.02), "filed": its latest filings}} from the collected ones (research.archive["sec"], a week old at most)."""
    out = {}
    for t, rec in (sec or {}).items():
        f = (rec or {}).get("f") or []
        results = sorted(x[0] for x in f if x[1] == "8-K" and "2.02" in x[2])
        figures = results + [x[0] for x in f if x[1] in FIGURES]
        sold = next((x[0] for x in f if x[1].startswith("424B")), None) if f and f[0][1] in ("S-1", "F-1") else None
        gaps = [parse_iso(b) - parse_iso(a) for a, b in zip(results, results[1:])][-12:]
        due = iso(parse_iso(results[-1]) + min(gaps) - timedelta(days=RESULTS_MARGIN)) if len(gaps) >= 4 else None
        lately = [x[0] for x in f if x[1] in ("8-K",) + FIGURES][-6:]
        chiefs = max((x[0] for x in f if x[1] == "8-K" and "5.02" in x[2]), default=None)
        out[t] = {k: v for k, v in (("last", max(figures, default=None)), ("due", due), ("listed", sold), ("chiefs", chiefs), ("filed", lately)) if v}
    return out


def results_hours(sec):
    """{ticker: "before" or "after"}: when the American companies publish their results, before the open or after the close, as their
    last four filings of them show. On the day itself it tells whether the session of that day reacts or the next one."""
    out = {}
    for t, rec in (sec or {}).items():
        at = [parse_iso(x[0]).astimezone(outside.NY) for x in (rec or {}).get("f") or [] if x[1] == "8-K" and "2.02" in x[2]][-4:]
        if len(at) >= 3:
            out[t] = "after" if sum(x.hour >= outside.close_hour(x.date()) for x in at) * 2 > len(at) else "before"
    return out


def before_listing(title, names):
    """Does the headline speak of this company's listing as still to come? One that names a company that is private yet may
    mean that one's, unless it speaks of "IPOs", of both."""
    got = AHEAD_IPO_RE.search(title or "")
    if got:
        return not IPO_LATER_RE.search(title) and (got.group(1).lower() == "ipos" or not STILL_PRIVATE_RE.search(title))
    got = EYES_IPO_RE.search(title or "")
    return bool(got) and not STILL_PRIVATE_RE.search(title) and not IPO_LATER_RE.search(title) and any(
        0 <= title.lower().find(w.lower()) < got.start() for w in names if w)


def told_long_ago(e, dates, filed, results_on=None, names=()):
    """Is this headline about results, a listing or a change of chief that the company's own filings date to long before it? Returns that
    day, or "". From Christmas Eve to Dec 26 four of eighteen alerts were such: "Palantir Q2 2026: Revenue $1.935B" on
    Dec 25 (results of August, and another quarter was out since), "Anthropic Prices $83 IPO" on Dec 26 (Nov 18). The
    reader cannot know the dates, and each also spoke for a rise in the forecast. dates: filing_dates of this company;
    filed: when it filed an 8-K or figures lately; results_on: the day its next results are expected, when known; names: how headlines call it.

    It says nothing when in doubt: from the day new results may come, near any filing of the company, and when the
    words speak of a change of guidance, a warning or a delay, which may run ahead of the filing. Of the 5,800 headlines
    on the seven American stocks collected from Dec 9 to 26 it finds about fifty; read by hand, the ten that mattered
    (weight 4 and 5) were all old."""
    if e.get("wrong"):                       # the owner said so (amend.py)
        return "!"
    if e.get("undated"):                     # see mark_undated: old, and nobody knows how old
        return "?"
    if e.get("first"):
        return e["first"][:10]
    at, title = parse_iso(e["at"]), e.get("title") or ""
    if dates.get("listed") and at - parse_iso(dates["listed"]) > timedelta(days=RESULTS_FRESH) and before_listing(title, names):
        return dates["listed"][:10]
    if (e["stockId"] == "macro" or e.get("source", "").startswith("SEC") or e.get("kind") in ("opinion", "plan")
            or e.get("classifiedBy") != "model" or e.get("subject") != 2 or any(abs(at - x) <= timedelta(days=RESULTS_FRESH) for x in filed)):
        return ""
    if e.get("guided"):                      # see mark_retold
        return e["guided"][:10]
    first = min((k for k in (title.lower().find(w.lower()) for w in names if w) if k >= 0), default=99)
    if (e.get("rule") == "earnings" and dates.get("last") and dates.get("due") and not NEW_FIGURES_RE.search(title)
            and (first <= 30 or not names)):         # "Oracle reports strong demand, boosting Nvidia" is about Oracle's results
        near = results_on and abs(at - results_on) <= timedelta(days=RESULTS_FRESH)
        if parse_iso(dates["last"]) + timedelta(days=RESULTS_FRESH) < at < parse_iso(dates["due"]) and not near:
            return dates["last"][:10]
    # On Dec 27 2026 at 02:30 the bot sent "Jensen Huang resigns" three times, from reports dated Dec 25 and 26: the news
    # of Nov 12, and he was back in office since Nov 23. A change at the head of a company is filed within four business
    # days, and when it is real, a report of it is found within minutes; only one found half a day late is doubted.
    # On Dec 30 he "resigned" again, in a report found within two hours: "After Jensen Huang's Resignation, ...". There the
    # change is what came before the news, so it is old whenever it is found, unless the rest of the headline tells of another.
    since = CHIEF_AFTER_RE.search(title)
    late = bool(e.get("foundAt")) and CHIEF_RE.search(title) and parse_iso(e["foundAt"]) - at >= timedelta(hours=CHIEF_LATE_HOURS)
    if e.get("rule") == "management" and dates.get("chiefs") and (late or (since and not CHIEF_RE.search(title[since.end():]))):
        if timedelta(days=RESULTS_FRESH) < at - parse_iso(dates["chiefs"]) < timedelta(days=CHIEF_DAYS):
            return dates["chiefs"][:10]
    if (e.get("rule") == "ipo" and dates.get("listed") and at - parse_iso(dates["listed"]) > timedelta(days=RESULTS_FRESH)
            and IPO_SELF_RE.search(title) and not IPO_LATER_RE.search(title)):
        return dates["listed"][:10]
    return ""


CLOCK_V = 1               # of sources.BING_CLOCK and FINNHUB_CLOCKS: one higher and the headlines kept are gone over once ...
CLOCK_FROM = "2027-01-02T02:17:00Z"      # ... those found before the clocks were put right at the door


def mend_times(events, state):
    """Once: the times of the headlines kept from before these clocks were known to be off, on the site and in the archive that the learning
    reads (there it decides which session a headline is measured by), and the record of how late headlines are found."""
    n = 0
    for e in events:
        clock = sources.BING_CLOCK if e.get("via") == "bing" else sources.FINNHUB_CLOCKS.get(e.get("source")) if e.get("via") == "finnhub" else None
        if clock and "" < (e.get("foundAt") or "") < CLOCK_FROM:
            right = parse_iso(e["at"]).replace(tzinfo=clock).astimezone(timezone.utc)
            if right <= parse_iso(e["foundAt"]) + timedelta(minutes=20):
                e["at"], n = iso(right), n + 1
    for x in state.get("lags") or []:
        if x.get("via") == "bing" and x.get("h", 0) >= 7.9:
            x["h"] = round(max(0.0, x["h"] - 8), 1)
    print(f"[info] the times of {n} headlines were put right")


def mark_redated(new_events, archive):
    """Remember on a new headline the day it was first dated, when the archive has the very same one from days before. Search
    engines give an old article a new date: on Dec 27 2026 "Nvidia subpoenaed by Justice Department", of Dec 2, rang as new,
    and on Dec 18 "Fed holds interest rates steady", of another meeting, the day after the Fed had raised them."""
    asked = [e for e in new_events if e.get("weight", 1) >= 3 and (e.get("kind") not in ("move", "opinion") or len(re.sub(r"\W+", "", e["title"])) >= REDATED_LONG)]
    seen = {e["id"]: e["at"] for e in archive() or []} if asked else {}
    for e in asked:
        if e["id"] in seen and parse_iso(e["at"]) - parse_iso(seen[e["id"]]) > timedelta(days=REDATED_DAYS):
            e["first"] = seen[e["id"]]


LATE_HOURS, SOON_HOURS = 6, 2          # a headline is late when it is found this long after its date, and is usually found so soon
UNDATED_DAY, UNDATED_KNOWN = 5, 10     # so many late ones of an outlet in a day, and so many of its headlines from before, to doubt its dates


def found_after(e):
    """Hours between a headline's date and the moment the search found it."""
    return (parse_iso(e["foundAt"]) - parse_iso(e["at"])).total_seconds() / 3600 if e.get("foundAt") else 0.0


def mark_undated(rows, now):
    """Some days an outlet puts a new date on its old articles. On Jan 1 2027 Stocktwits did it to 32 of the 33 that were found
    that day, and three of them rang: "Anthropic Hits $16.8B Revenue Ahead Of Planned Holiday Listing" six weeks after the
    listing. What gives it away is the finding: this outlet's new articles are found within minutes, and these all came hours
    after the time written on them. So when most of an outlet's headlines used to be found soon, and on one day five or more
    are found late and hardly any soon, the late ones of that day are old, and nobody knows from when. An outlet that is
    always found late (scanx.trade) is only slow. Over Dec 9 to Jan 1 this marks three days of two outlets, Stocktwits and
    Notebookcheck, and nothing that was new. The leading press is left alone. Returns how many it marked."""
    by = {}
    for e in rows:
        if e.get("foundAt") and e.get("source") and e.get("quality", 0) < 0.9 and 0 <= found_after(e) <= 120:
            by.setdefault(e["source"], []).append(e)
    n = 0
    for mine in by.values():
        today = {e["title"]: found_after(e) for e in mine if now - parse_iso(e["foundAt"]) <= timedelta(hours=24)}
        late = [t for t, h in today.items() if h >= LATE_HOURS]
        if len(late) < UNDATED_DAY or sum(h < SOON_HOURS for h in today.values()) > len(late) / 5:
            continue
        before = {e["title"]: found_after(e) for e in mine if now - parse_iso(e["foundAt"]) > timedelta(hours=24)}
        if len(before) < UNDATED_KNOWN or sum(h < SOON_HOURS for h in before.values()) * 2 < len(before):
            continue
        for e in mine:
            if e["title"] in late and today.get(e["title"]) is not None and now - parse_iso(e["foundAt"]) <= timedelta(hours=24) and not e.get("undated"):
                e["undated"] = True
                n += 1
    return n


LONE_BACK = timedelta(days=200)        # how far back the archive is asked whether a late headline is an old one
LONE_FIGURE, LONE_WORDS = 0.3, 0.45    # what it must share with the old one: of the shorter when both name the same sum, or of both together


def told_by(e, rows, stocks_by_id, weigh):
    """Who else tells what a headline found hours after its date does? (does another outlet tell it, the day an older headline
    told it or ""). Only for an English headline of a lesser outlet that a search brought: the leading press is believed by
    itself, and Hebrew headlines have too few words to be matched; for these it says that somebody does."""
    if (e.get("quality", 0) >= 0.9 or e.get("via") not in ("google", "bing", "yahoo") or HEB_RE.search(e["title"]) or found_after(e) < LATE_HOURS):
        return True, ""
    own, at = own_words(stocks_by_id.get(e["stockId"])), parse_iso(e["at"])
    words_of = lambda x: notify.gist(bare_title(x["title"], x.get("source", "")), own)
    total = lambda ws: sum(max(0.1, weigh(w)) for w in ws)
    mine, then = words_of(e), []
    for x in rows:
        if x["stockId"] != e["stockId"] or x is e:
            continue
        ahead = at - parse_iso(x["at"])
        near = ahead <= timedelta(hours=notify.TOLD_HOURS)
        if ahead > LONE_BACK or (near and (x["id"] == e["id"] or x.get("source") == e.get("source"))):
            continue
        its = words_of(x)
        both = mine & its
        if len(both) < 2 or notify.other_sums(mine, its):
            continue
        share = total(both) / total(mine | its)
        if near:
            if len(both) >= 3 and share >= REPEAT_SHARE:
                return True, ""
        elif (len(both) >= 4 and share >= LONE_WORDS) or (any(notify.FIGURE_RE.fullmatch(w) for w in both)
                                                         and total(both) >= LONE_FIGURE * min(total(mine), total(its))):
            then.append(x["at"])
    return False, min(then, default="")


def mark_lone(new_events, archive, stocks_by_id):
    """A late headline that no other outlet tells these days, and that an older one told: an old article under a new date. On
    Jan 1 2027 "AMD Stock Spikes 6% After CFO Claims Total Addressable Market To Hit $3 Trillion" rang, of Sep 8, and
    "Anthropic Hits $16.8B Revenue Ahead Of Planned Holiday Listing", of Oct 14. Late and alone is not enough: of the 21 that
    rang so from Dec 10 to Jan 1 four were news, that Anthropic joins the Nasdaq 100 among them. Those ring with a word of
    warning (see run)."""
    asked = [e for e in new_events if e.get("weight", 1) >= 3 and e.get("kind") != "opinion" and not e.get("first") and found_after(e) >= LATE_HOURS
             and e["stockId"] != "macro"]                 # a central bank raises rates again and again, in the same words
    rows = (archive() or []) if asked else []
    weigh = notify.term_weights(x["title"] for x in rows) if rows else None
    for e in asked if rows else []:
        others, then = told_by(e, [*rows, *new_events], stocks_by_id, weigh)
        if not others and then:
            e["first"] = then


RETOLD_FROM, RETOLD_BACK = timedelta(hours=notify.TOLD_HOURS), timedelta(days=60)
RETOLD_V = 3              # of the rule below: one higher and it goes once over every headline kept, not only the new ones
GUIDE_RE = re.compile(r"\bguidance\b|\b(?:out ?look|forecasts?)\b|תחזית", re.I)
GUIDE_UP_RE = re.compile(r"\b(?:rais\w+|hik\w+|lift\w*|boost\w*|increas\w+|ups)\b|מעל[הת]|העל[הת]", re.I)
GUIDE_DOWN_RE = re.compile(r"\b(?:cut\w*|lower\w*|slash\w*|trim\w*|reduc\w+)\b|מוריד|הוריד|חתכ|מקצצ", re.I)
# A headline that only tells that a chief is back in office, from its first words to its end; and one that tells that a chief left.
BACK_RE = re.compile(r"^(?:\W*\w[\w.&'’-]*\s+){1,4}(?:reinstates|returns as|returns to (?:the )?(?:helm|post|job|role)|(?:is |was )?reinstated as|is back as)\b[^:;|—–]*$|"
                     r"^[^:;|—–]{0,40}(?:מחזירה|החזירה|חוזר|חזר|שב|הוחזר)\b[^:;|—–]{0,40}(?:לתפקיד|לכהן|למנכ)[^:;|—–]*$", re.I)
GONE_RE = re.compile(r"\b(?:resign(?:s|ed)|step(?:s|ped) (?:down|aside)|oust(?:s|ed)|fire[sd]|quits?|departs|(?:is|are) out (?:at|as))\b|"
                     r"(?<![א-ת])(?:מתפטר|התפטר|פורש|פרש|הודח|פוטר)(?![א-ת])", re.I)
CHIEF_BACK_RE = re.compile(r"\breinstat\w*|\b(?:returns?|returned|returning|back) as\b|\breturn(?:s|ed)? to (?:the )?(?:helm|post|job|role)\b|\breturn as\b|חוזר לתפקיד|חזר לתפקיד|חזרתו לתפקיד", re.I)
GONE_DAYS = 14            # so lately must two outlets have told that he left for his return to be news again
GUIDE_DAYS, GUIDE_OUTLETS = 10, 3     # days after results in which the change of guidance told with them is reported; outlets at once: it is new


def guided(title):
    """Which way a headline says a company changed its guidance: 1, -1, or 0."""
    return bool(GUIDE_UP_RE.search(title)) - bool(GUIDE_DOWN_RE.search(title)) if GUIDE_RE.search(title) else 0


def who_came_back(rows, st):
    """The surname of the one these headlines on a chief's return are about: that of the full name most of them have. "" in doubt."""
    firm, seen = {w.lower() for w in re.findall(r"[A-Za-z]+", (st or {}).get("nameEn") or "")}, {}
    for x in rows:
        for a, b in set(re.findall(r"(?=\b([A-Z][a-z]+) ([A-Z][a-z]+)\b)", x["title"])):
            if not {a.lower(), b.lower()} & firm:
                seen.setdefault((a, b), set()).add(x.get("source"))
    best = max(seen, key=lambda k: len(seen[k]), default=None)
    return best[1] if best and len(seen[best]) >= 2 else ""


# How far a law has come, by an English headline: passed by Congress, before the president, in force. Who tells of a stage that is over tells an old story.
LAW_PASS = re.compile(r"(?<![a-z])(?:(?:house|senate|congress|lawmakers) (?:\w+ ){0,3}(?:pass(?:es|ed)?|approv(?:es?|ed)|clears?|cleared|votes?|voted)"
                      r"|pass(?:es|ed) (?:the )?(?:house|senate|congress))(?![a-z])", re.I)
LAW_DESK = re.compile(r"(?<![a-z])(?:(?:will not|won[’']t|would not|refus(?:es?|ed|ing) to|declin(?:es?|ed|ing) to|decid(?:es?|ed) not to) (?:sign|veto)|without (?:\S+ )?signature"
                      r"|(?:let|lets|letting|allows?|allowing) .{0,60}?become law|to become law)(?![a-z])", re.I)
LAW_FORCE = re.compile(r"(?<![a-z])(?:(?:becomes|became|has become|is now) law|signed into law)(?![a-z])", re.I)         # "takes effect" is said of other rules as well
LAW_TALK = frozenset("trump donald president white bill law act pass congress sign signature veto become effect force let allow without step january december".split())
LAW_DAYS, LAW_SAME = 14, 2           # how long a law in force speaks against news of its making, and the words they share at least


def law_stage(title):
    """1 passed, 2 before the president, 3 in force, 0 for neither."""
    force = LAW_FORCE.search(title)
    if force and not re.search(r"(?<![a-z])(?:if|unless|until|before|could|would|may|might|when)(?![a-z])", title[:force.start()], re.I):
        return 3
    return 2 if LAW_DESK.search(title) else 1 if LAW_PASS.search(title) else 0


def mark_retold(new_events, archive, stocks_by_id, dates, recent=()):
    """Remember on a new headline that would ring the day its story was first told, when the archive shows that it was told
    more than three days ago (the told list's reach) and the headline adds nothing. Four kinds, all without the model:
    - the return of a chief who is back already: two outlets told of it, and no two since that he left again. On Jan 1 2027
      "Nvidia reinstates Jensen Huang as CEO" rang, found within two hours of its date, for the news of Nov 24
      (recent: the headlines of the last days, which the archive may not have yet);
    - a sum of money or a vote, all of whose telling was done before (notify.nothing_new);
    - a law on its way, when two outlets told a day before or more that it is in force. On Jan 2 2027 "Trump says he will not sign US export controls
      bill on chips" rang, with that morning's date, a day after the law took effect; on Dec 30 "House passes chip export bill 331-0", of Dec 22;
    - a change of guidance in the direction already reported with the last results. told_long_ago leaves every change of
      guidance alone, since one may come ahead of its filing; on Dec 30 2026 "Palantir lifts 2026 guidance after 95.9%
      revenue jump" and another like it rang for the results of Nov 2. When three outlets report it within a day it may
      be a second change, and rings; and a filing beside it brings it back (mark_old_news)."""
    asked = [e for e in new_events if e.get("weight", 1) >= 3 and e.get("kind") not in ("move", "opinion", "recap") and not e.get("first")]
    figure = lambda e: any(notify.FIGURE_RE.fullmatch(w) for w in notify.gist(bare_title(e["title"], e.get("source", "")), own_words(stocks_by_id.get(e["stockId"]))))
    back = lambda e: e.get("rule") == "management" and bool(BACK_RE.search(bare_title(e["title"], e.get("source", ""))))
    gone = lambda e: e.get("rule") == "management" and bool(GONE_RE.search(e["title"])) and not CHIEF_BACK_RE.search(e["title"])
    asked = [e for e in asked if (e.get("rule") == "earnings" and guided(e["title"])) or figure(e) or back(e) or law_stage(e["title"]) in (1, 2)]
    kept = (archive() or []) if asked else []
    weigh = None
    for e in asked:
        sid, at, title = e["stockId"], parse_iso(e["at"]), bare_title(e["title"], e.get("source", ""))
        own = [x for x in kept if x["stockId"] == sid and x["id"] != e["id"] and not x.get("past")]
        if back(e):
            then = [x for x in own if RETOLD_FROM < at - parse_iso(x["at"]) < timedelta(days=CHIEF_DAYS) and x.get("rule") == "management" and CHIEF_BACK_RE.search(x["title"])]
            filed = dates.get((stocks_by_id.get(sid) or {}).get("ticker")) or {}
            # who told lately that he left. Reports that were old themselves do not count
            say = {x.get("source") for x in [*own, *new_events, *recent] if x["stockId"] == sid and gone(x) and -timedelta(hours=1) <= at - parse_iso(x["at"]) < timedelta(days=GONE_DAYS)
                   and (x.get("was") or x).get("weight", 1) >= 4 and not told_long_ago({k: v for k, v in x.items() if k != "first"}, filed, [])}
            if len({x.get("source") for x in then}) >= 2 and len(say) < 2 and (HEB_RE.search(title) or who_came_back(then, stocks_by_id.get(sid)) in title):
                e["first"] = min(x["at"] for x in then)
            continue
        stage = law_stage(title)
        if stage in (1, 2):
            about = lambda t: notify.gist(t) - LAW_TALK
            mine = about(title)
            same = [(s, x) for s, x in ((law_stage(x["title"]), x) for x in kept if not x.get("past")) if s and len(mine & about(bare_title(x["title"], x.get("source", "")))) >= LAW_SAME]
            done = {x.get("source") for s, x in same if s == 3 and timedelta(days=1) <= at - parse_iso(x["at"]) < timedelta(days=LAW_DAYS)}      # a law concerns many
            word = next((w for w in ("sign", "veto") if w in title.lower()), "")          # he said on Dec 24 that he would not veto, and on the 27th that he would not sign
            then = [x["at"] for s, x in same if s == stage and x["stockId"] == sid and word in x["title"].lower() and at - parse_iso(x["at"]) > RETOLD_FROM]
            if len(done) >= 2 and then:
                e["first"] = min(then)
                continue
        way, last = guided(title), (dates.get((stocks_by_id.get(sid) or {}).get("ticker")) or {}).get("last")
        if e.get("rule") == "earnings" and way and last and at - parse_iso(last) > timedelta(days=GUIDE_DAYS):
            since = parse_iso(last) - timedelta(days=1)
            then = [x for x in own if since <= parse_iso(x["at"]) <= since + timedelta(days=GUIDE_DAYS + 1) and guided(x["title"]) == way]
            today = {x.get("source") for x in [*own, *new_events] if x["stockId"] == sid and guided(x["title"]) == way
                     and x.get("rule") == "earnings" and abs(at - parse_iso(x["at"])) <= timedelta(days=1)}
            if then and len(today | {e.get("source")}) < GUIDE_OUTLETS:
                e["guided"] = min(x["at"] for x in then)
                continue
        older = [x for x in own if RETOLD_FROM < at - parse_iso(x["at"]) < RETOLD_BACK and (x.get("dir") or 0) * (e.get("dir") or 0) >= 0]
        if older:
            weigh = weigh or notify.term_weights(x["title"] for x in kept)
            hit = notify.nothing_new(title, [(bare_title(x["title"], x.get("source", "")), x.get("source")) for x in older], own_words(stocks_by_id.get(sid)), weigh)
            if hit:
                e["first"] = min(older[i]["at"] for i in hit)


def mark_old_news(events, stocks_by_id, dates, filed=None, results_on=None):
    """Such a story stays on the site and says so. It does not ring, nor lean on the forecast, nor explain a move. What it
    was before is kept, and comes back when a filing turns up beside it."""
    n = 0
    for e in events:
        sid = e["stockId"]
        d = dates.get((stocks_by_id.get(sid) or {}).get("ticker"))
        if not e.get("first") and not e.get("undated") and not e.get("wrong") and (
                not d or (e.get("rule") not in ("earnings", "ipo", "management") and not e.get("past")
                          and not (d.get("listed") and before_listing(e.get("title"), own_words(stocks_by_id.get(sid)))))):
            continue
        d = d or {}
        was = e.get("was") or {}
        day = told_long_ago(dict(e, kind=was.get("kind", e.get("kind"))), d, [parse_iso(x) for x in [*((filed or {}).get(sid) or []), *(d.get("filed") or [])]], (results_on or {}).get(sid),
                            own_words(stocks_by_id.get(sid)))
        if day and not (e.get("past") and e.get("weight", 1) <= 2 and not e.get("important")):
            e["was"] = dict({k: e.get(k) for k in ("weight", "kind", "important", "noAlert")}, **({"noAlert": was.get("noAlert")} if e.get("past") else {}))
            e.update(past=day, kind="recap", weight=min(e.get("weight", 1), 2), important=False, noAlert="past")
            n += 1
        elif not day and e.get("past"):
            for k, v in was.items():
                e.pop(k, None) if v is None else e.update({k: v})
            e.pop("past"), e.pop("was", None)
    return n


REASON_RANK = {"opinion": 1, "recap": 1, "move": 2}     # something that happened speaks first


def best_reason(events, sid, mv, peer_ids=(), view="", category=None):
    """The item that explains the move best: an event before an opinion, an opinion before a report of the move
    itself, then by weight, the company's own news before others', the newest of equals. When a whole sector or the
    whole market moved, news about another company of the sector or about the economy counts too: on Dec 22 AMD fell
    before the open on a chip export law, and its own news held only an analyst's opinion. News that is not the
    company's own has to be weightier, and to lean the way the stock moved: for its sector, when it is general."""
    ids = {sid} | ({"macro"} if view in ("sector", "market") else set()) | (set(peer_ids) if view == "sector" else set())

    def fits(e):
        if e["stockId"] == sid:
            return explains(e, mv)
        lean = macro_lean(e, category) if e["stockId"] == "macro" else e.get("dir") or 0
        return e.get("weight", 1) >= 4 and lean * mv["changePct"] > 0 and explains(dict(e, dir=lean), mv)
    fit = [e for e in events if e["stockId"] in ids and fits(e)]
    return min(fit, key=lambda e: (REASON_RANK.get(e.get("kind"), 0), -e.get("weight", 1), e["stockId"] != sid,
                                   -parse_iso(e["at"]).timestamp()), default=None)


def reason_from(why, sid, names):
    """Whose news the reason is, when it is not the company's own."""
    if not why or why["stockId"] == sid:
        return "ידיעה על הענף" if why and why.get("sect") else ""
    return f"ידיעה על {names[why['stockId']]}" if why["stockId"] in names else "חדשות כלליות"


REPEAT_SHARE = 0.22       # what two headlines must share of the weight of all their words, to be one story in the queue


def mark_repeats(candidates, known, stocks_by_id):
    """Mark the unread headlines that tell a story again: e["rep"] is 2 when the model has already read that
    story for the stock (a stored item within 48 hours of it), 1 when a better unread headline in the list tells
    it, 0 otherwise. Of the 298 headlines waiting on the night of Dec 21, 123 repeated a story already read.
    A repeat is not dropped or given the first one's reading (the match is loose: two different stories can
    share words); it goes to the back of the reading order. The leading press (quality 0.9 and up) is never marked.

    Words are weighed by how rare they are (notify.term_weights), and two headlines that name different sums tell
    two stories. Until Dec 23 two words in common were enough when they were a fifth of all. On the 234 important
    headlines of Dec 10 to 23 marked by hand by the event each reports, that sent 47 of 98 first reports to the back
    along with 110 of 136 repeats; this sends 32 and 103. At 0.20, where it catches as many repeats as the old rule,
    it holds back 16 and 19 first reports in the two weeks, against 21 and 26. Hebrew headlines are matched as before."""
    weigh = notify.term_weights(e["title"] for e in [*(known or []), *candidates])
    total = lambda ws: sum(max(0.1, weigh(w)) for w in ws)
    names = {}

    def tells(e):
        sid = e["stockId"]
        if sid not in names:
            names[sid] = own_words(stocks_by_id.get(sid))
        ws = notify.gist(e["title"], names[sid])
        return {"at": parse_iso(e["at"]), "he": bool(HEB_RE.search(e["title"])), "ws": ws, "w": total(ws), "stems": story_words(e, stocks_by_id)}

    def one_story(a, b):
        if abs((a["at"] - b["at"]).total_seconds()) > 48 * 3600:
            return False
        if a["he"] or b["he"]:
            return bool(a["stems"]) and same_story(a["stems"], b["stems"])
        both = a["ws"] & b["ws"]
        if len(both) < 3 or notify.other_sums(a["ws"], b["ws"]):
            return False
        w = total(both)
        return w >= REPEAT_SHARE * (a["w"] + b["w"] - w)

    wanted = {e["stockId"] for e in candidates}
    read, told = {}, {}
    for e in known or []:
        if e.get("classifiedBy") == "model" and e.get("at") and e["stockId"] in wanted:
            read.setdefault(e["stockId"], []).append(tells(e))
    for e in sorted(candidates, key=worth, reverse=True):
        me = tells(e)
        near = lambda pool: any(one_story(me, x) for x in pool.get(e["stockId"], []))
        e["rep"] = 0 if e.get("quality", 0) >= 0.9 else 2 if near(read) else 1 if near(told) else 0
        told.setdefault(e["stockId"], []).append(me)
    return candidates


def reading_order(candidates, stocks_by_id):
    """The order headlines go to the model in. The day has fewer calls than headlines, so what is read first
    matters: headlines that tell a new story before repeats of one (see mark_repeats); among them every
    stock's best headline before any stock's second (a flood about one stock does not hold the others back),
    the focus stocks first, and within a stock by worth."""
    by = {}
    for e in candidates:
        by.setdefault((e["stockId"], e.get("rep", 0)), []).append(e)
    ranked = []
    for (sid, tier), evs in by.items():
        focus = bool((stocks_by_id.get(sid) or {}).get("focus"))
        ranked += [(tier, k, not focus, e) for k, e in enumerate(sorted(evs, key=worth, reverse=True))]
    ranked.sort(key=lambda x: x[:3])
    return [e for _, _, _, e in ranked]


TAUGHT = {"he": ""}        # the Hebrew headlines the owner sent back, as the reader is told of them (amend.taught)
REDO_SYSTEM = """You write the Hebrew of one financial news item again. The reader sent back what he got ("was") as wrong or unclear. Work from the English headline, never from "was".
Return only JSON with the same keys "was" has: {"he":<the headline>,"why":<1-2 short sentences: what happened and why it matters for the company>,"effect":<1 short sentence: the likely effect on the share price and what it depends on>}
- Say exactly what the headline says: who did what to whom, which way, and every figure as it stands. Add nothing.
- Natural Hebrew, as Globes or Calcalist would write it: short, active verbs, no word-for-word translation, full sentences.
- Names: {glossary}. companyHe is the company's own name in Hebrew. Product names and tickers stay in English.
- Hebrew letters, digits and those English names only.""".replace("{glossary}", GLOSSARY)
REDO_TRIES = 8             # scans in which a wording sent back waits for the model


def redo_hebrew(events, stocks_by_id, state):
    """The items whose Hebrew the owner sent back (amend.py): written again by the model, and he is told how they read now."""
    for e in [e for e in events if e.get("redo")]:
        st = stocks_by_id.get(e["stockId"], {})
        if HEB_RE.search(e["title"]):
            e.pop("redo")
            safe(say, f"הכותרת הזאת נכתבה בעברית באתר עצמו ({e.get('source', '')}), ולכן אין לה תרגום: {e['title']}")
            continue
        was = {k: e[f] for k, f in (("he", "titleHe"), ("why", "summary"), ("effect", "effect")) if e.get(f)}
        got = ask_model(CLASSIFY_MODELS, REDO_SYSTEM, json.dumps(
            {"company": st.get("nameEn") or st.get("name") or "macro", **({"companyHe": he_name(st)} if st else {}), "headline": bare_title(e["title"], e.get("source", "")), "was": was},
            ensure_ascii=False), max_tokens=2000)
        new = {k: clean_he(str((got or {}).get(k) or "").strip()) for k in was}
        he = new.get("he") or ""
        if HEB_RE.search(he) and he != was.get("he") and not wrong_name(e["title"], he, st):
            e.pop("redo")
            e.pop("heBy", None)
            e["titleHe"] = clip(he, 300)
            for k, f, n in (("why", "summary", 400), ("effect", "effect", 300)):
                if HEB_RE.search(new.get(k) or ""):
                    e[f] = clip(new[k], n)
            amend.rewritten(state.get("marks"), e, was.get("he", ""))
            safe(say, f"ניסחתי מחדש: {e['titleHe']}" + (f"\n{e['summary']}" if "why" in was else "") + f"\nבמקור: {bare_title(e['title'], e.get('source', ''))}")
            continue
        e["redo"] = int(e["redo"]) + 1
        if got or e["redo"] > REDO_TRIES:
            e.pop("redo")
            safe(say, f"לא הצלחתי לנסח אותה טוב יותר. הכותרת במקור: {bare_title(e['title'], e.get('source', ''))}")


def refine_with_model(candidates, stocks_by_id, granted=None, waits=None, ripe=None):
    """Let the language model re-read the new headlines. Returns the events to keep. granted: None for live news,
    which is paced through the day on the reader's own count; a number for old headlines (the backfill), which
    may make that many calls now. From the queue (read_with_queue) come waits, which says of an unread headline
    whether it still waits for the reader and is then not kept on its keyword, and ripe, which says of the new
    stories waiting whether they are worth a call now."""
    calls, who = 0, "read" if granted is None else "backfill"
    candidates = reading_order(candidates, stocks_by_id)
    fresh, again = [e for e in candidates if not e.get("rep")], [e for e in candidates if e.get("rep")]
    while fresh or again:
        if calls >= CLASSIFY_MAX_CALLS or BUDGET["used"] >= MODEL_DAILY_CAP - CALLS_KEPT:
            break
        if granted is not None:
            if calls >= granted:
                break
        # live news keeps to the pace for this hour. It still gets one call when the reader has been silent for
        # READ_IDLE_MIN minutes, so new headlines never wait much longer than that while the day's calls last; and one
        # when a headline would ring on its keyword, about two a day: of eight such that the reader got to from Dec 24
        # to 31, 2026, it found one worth an alert
        elif not (calls == 0 and CALLS.get("read", 0) < read_cap() and (reader_idle() or any(e.get("important") for e in fresh))) \
                and (CALLS.get("read", 0) >= classify_allowance() or (ripe and not ripe(fresh))):
            # and war.CALLS_A_DAY times a day news of the war is read ahead of the pace, a quarter of an hour after the last call
            if calls or CALLS.get("read", 0) >= read_cap() or CALLS.get("war", 0) >= war.CALLS_A_DAY or not reader_idle(minutes=war.WAIT_MIN) \
                    or not any(war.unread(e) for e in fresh):
                break
            CALLS["war"] = CALLS.get("war", 0) + 1
        chunk = fresh[:CLASSIFY_BATCH]
        chunk += again[:min(REPEATS_A_CALL, CLASSIFY_BATCH - len(chunk))]
        taken = {id(e) for e in chunk}
        fresh, again = [e for e in fresh if id(e) not in taken], [e for e in again if id(e) not in taken]
        payload, told_given = [], set()
        for i, e in enumerate(chunk):
            st = stocks_by_id.get(e["stockId"], {})
            payload.append({"i": i, "company": st.get("nameEn") or st.get("name") or "macro",
                            **({"companyHe": he_name(st)} if st else {}),
                            "sector": st.get("category", "macro"), "status": st.get("status", ""),
                            "headline": bare_title(e["title"], e.get("source", "")), "source": e["source"]})
            if e.get("snippet"):
                payload[-1]["snippet"] = e["snippet"]
            if e.get("sect"):
                payload[-1]["about"] = "sector"
            if CAPS.get(e["stockId"]):
                payload[-1]["marketCap"] = cap_text(e["stockId"])
            if TOLD.get(e["stockId"]) and e["stockId"] not in told_given:      # once a company, on its first item
                told_given.add(e["stockId"])
                payload[-1]["already_told"] = TOLD[e["stockId"]]
        calls += 1
        got = ask_model(CLASSIFY_MODELS, CLASSIFY_SYSTEM + TAUGHT["he"], json.dumps(payload, ensure_ascii=False), max_tokens=8000)
        if not got:
            break   # model unavailable: the remaining headlines keep their keyword classification
        if granted is None and LLM.get("ok"):
            LLM["readAt"] = LLM["ok"]
        CALLS[who] = CALLS.get(who, 0) + 1
        for item in got.get("items", []):
            try:
                e = chunk[int(item["i"])]
                kind = item.get("type") if item.get("type") in TYPE_LABELS else "other"
                d = max(-1, min(1, int(item.get("dir", 0))))
                w = max(1, min(5, int(item.get("weight", 1))))
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            is_macro = e["stockId"] == "macro"
            READ_IDS.add(e["id"])
            he = right_word(clean_he(str(item.get("he") or "").strip()), e["title"])
            he = he if HEB_RE.search(he) else ""
            amiss = misfit(e["title"], he, e.get("snippet"), stocks_by_id.get(e["stockId"]))
            if amiss == "other":             # the texts of another headline of this batch: none of them is this one's
                item = dict(item, why="", reason="", effect="")
            big = None if is_macro or not item.get("relevant", True) or item.get("kind") in ("opinion", "move", "recap") \
                else big_dividend(e["stockId"], e["title"])
            if big:
                kind, w, d = "dividend", max(w, 4), 0
                item = dict(item, effect=big["effect"], size=0)
            e.update(classifiedBy="model", norule=False, relevant=bool(item.get("relevant", True)), rule=kind,
                     label=TYPE_LABELS[kind], weight=w, dir=0 if is_macro else d,
                     impact=impact_word(0 if is_macro else d), summary=clip(right_word(clean_he(item.get("why") or item.get("reason") or ""), f"{e['title']} {he}"), 400),
                     type="macro" if is_macro else (kind if kind in ("analyst", "statement") else "news"))
            # a leader's words ring from weight 3, when they announce something about this company; a view does not
            heard = kind == "statement" and w >= 3 and item.get("kind") != "opinion" and item.get("subject") != 0
            e["important"] = e["relevant"] and e["quality"] >= 0.6 and (w >= 4 or heard)
            if he and amiss:
                e.pop("titleHe", None)          # the free translation, which keeps names and figures, writes it in this same scan
            elif he:
                e["titleHe"] = clip(own_hebrew(e["title"], he, e.get("source") or "") if HEB_RE.search(e["title"]) else he, 300)
                e.pop("heBy", None)
            if item.get("effect"):
                e["effect"] = clip(right_word(clean_he(item["effect"]), f"{e['title']} {he}"), 300)
            try:
                e["size"] = max(0, min(3, int(item.get("size", 0))))
            except (TypeError, ValueError):
                pass
            if item.get("horizon") in HORIZON_HE:
                e["horizon"] = item["horizon"]
            e.pop("snippet", None)       # the opening lines were for this reading only
            if item.get("kind") in KIND_MULT:
                e["kind"] = item["kind"]
            if item.get("subject") in (0, 1, 2):
                e["subject"] = item["subject"]
            e.pop("again", None)
            if item.get("again") in (1, True) and e["stockId"] in told_given:
                e["again"] = 1
            if is_macro:
                fx = item.get("effects") or {}
                e["effects"] = {c: max(-1, min(1, int(fx.get(c, 0) or 0))) for c in CATEGORIES}
    keep = []
    for e in candidates:
        if waits and e["id"] not in READ_IDS and waits(e):
            continue
        if e.get("relevant") is False or (e["stockId"] == "macro" and e.get("norule")):
            continue   # judged irrelevant, or a macro headline nobody could classify
        if e.get("norule") and e.get("classifiedBy") == "rules" and (e.get("quality", 0) < 0.9 or e.get("via") in SOURCE_NAMES):
            continue   # no model read it and no rule matched: only major press found by a search on the company is
                       # worth keeping. A feed read whole matches on a name alone ("רפאל" is also a first name)
        e.pop("norule", None)
        e.pop("relevant", None)
        if e.pop("rep", None) and e["id"] not in READ_IDS:
            e["copy"] = 1          # stored unread, as one more report of a story already read
        keep.append(e)
    return keep


JUDGE_SYSTEM = """You are the last check before a news alert rings on a private investor's phone. "told" are the alerts he already got in the last three days, newest first. "items" are new headlines that may ring now.
For every item give three answers:
- "same": did he already get this event? The number n of the alert in "told" that already told it, or 0. It is the same event when it is the same decision, deal, vote, ruling, figure or statement, also when the wording, the outlet, the currency or the angle differs, and when the item recaps, explains or reacts to it, or reports how prices moved because of it. The next step of an affair is another event: talks and then a signed deal, one chamber's vote and then the other's, a law and then the answer of another country, another contract, a new figure. When it is another event, 0.
- "of": when an earlier item of this list already tells the same event, that item's i. Otherwise -1.
- "news": 1 when the headline reports something that happened, was decided, was published or was said. 0 when it is a market wrap or a price move without a new event behind it, a list, a question, an explainer, a prediction or an opinion.
Examples. Told "Acme's credit rating cut by S&P over controls": "S&P downgrades Acme to A" is the same; "Acme sinks 4% as rating is cut" is the same; "Moody's also cuts Acme" is another event. Told "Acme in talks for a $2 billion loan": "Acme seeks $2B" is the same; "Acme secures $2 billion loan" is another event.
Return only JSON: {"items":[{"i":0,"same":0,"of":-1,"news":1}]}, one entry for every item."""
JUDGE_TOLD, JUDGE_ITEMS, JUDGED_KEEP = 40, 12, 250
# Does its answer, when the words bear it out, decide what rings? Since Dec 31 2026, after the third week of the exam, marked
# by hand before it answered. Replayed through all the rules, without it and with it: Dec 10-17: 88 alerts and 74, events told
# 58 and 57 of 60, repeats 27 and 14. Dec 17-23: 82 and 68, 45 and 46 of 50, 27 and 13. Dec 23-28: 96 and 81, 33 and 33 of 35, 43
# and 30; there one first report came 90 minutes late (Trump lets the chip law pass unsigned, called a repeat of its passing).
LOOK_LIVE = True
RECORD_DAILY = 0 if LOOK_LIVE else JUDGE_DAILY       # calls for the same look at what did not wait for the answer, for the record
LOOK_WAIT_HOURS = 12      # how long headlines may wait for a scan that has time for a second look at them


def look_row(at, e, live, v):
    """A line of the record: a headline, what was done with it, and what the second look said."""
    return {"at": at, "id": e["id"], "s": e["stockId"], "t": clip(e["title"], 120), "w": e.get("weight"), "live": live,
            **({k: clip(v[k], 100) if isinstance(v[k], str) else v[k] for k in ("same", "of", "news", "sure") if k in v} if v else {"none": 1})}


def second_look(items, told_log, names, now, record=False):
    """What the model makes of the headlines that may ring, given every alert of the last three days, on any company:
    {id: {"same": the alert it repeats, "of": the headline of this scan it repeats, "news": 0 or 1}}, or None without
    an answer. The reader marks repeats too ("again"), as one of twelve questions on sixteen headlines, and only against
    the same company's alerts: on Dec 22 it let "S&P Downgrades Nvidia" ring a quarter of an hour after "Nvidia
    credit rating cut by S&P". Words alone do no better: on the 292 headlines of Dec 10 to 23 marked by hand, whatever
    quieted half of the repeats also quieted China's answer to the chip law.
    record: these did not wait for the answer, or the rules held them back; it changes nothing about them."""
    if not items or CALLS.get("judge", 0) >= JUDGE_START + int((JUDGE_DAILY - JUDGE_START) * day_share(now)):
        return None                     # paced like the reader's, so that the evening in New York still has some
    if record and CALLS.get("record", 0) >= RECORD_DAILY:
        return None
    if OUTAGE["on"] or (CLOCK["start"] and time.monotonic() - CLOCK["start"] > MODEL_SECONDS * (0.5 if record else 0.75)):
        return None                     # a slow hour: the message does not wait for it, and the state not for a record. One model
                                        # that is busy does not count: on its first day that skipped the first headline to look at
    out = look_at(items, told_log, names, now)
    if out is not None:
        CALLS["judge"] = CALLS.get("judge", 0) + 1
        if record:
            CALLS["record"] = CALLS.get("record", 0) + 1
    return out


def look_at(items, told_log, names, now):
    """The question of the second look itself, and its answer by headline. "of" names the earlier headline of the same
    list, "ofId" its id."""
    told = [t for t in sorted(told_log, key=lambda t: t["at"], reverse=True) if now - parse_iso(t["at"]) < timedelta(hours=notify.TOLD_HOURS)][:JUDGE_TOLD]
    who = lambda sid: names.get(sid) or "general news"
    items = items[:JUDGE_ITEMS]
    got = ask_model(CLASSIFY_MODELS, JUDGE_SYSTEM, json.dumps(
        {"told": [{"n": i + 1, "when": parse_iso(t["at"]).astimezone(IL).strftime("%d.%m %H:%M"), "about": who(t["s"]), "headline": t["t"]} for i, t in enumerate(told)],
         "items": [{"i": i, "about": who(e["stockId"]), "headline": bare_title(e["title"], e.get("source", ""))} for i, e in enumerate(items)]},
        ensure_ascii=False), max_tokens=4000, models=2)      # room for a model that thinks before it answers; no tour of all six
    if not got:
        return None
    out = {}
    for item in got.get("items", []) if isinstance(got, dict) else []:
        try:
            i, n, of = int(item["i"]), int(item.get("same") or 0), int(item.get("of", -1) if item.get("of") is not None else -1)
            e = items[i]
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        out[e["id"]] = {"same": told[n - 1]["t"] if 0 < n <= len(told) else "", "of": items[of]["title"] if 0 <= of < i else "",
                        "ofId": items[of]["id"] if 0 <= of < i else "", "news": 0 if item.get("news") in (0, False, "0") else 1}
    return out


def borne(looks, items, stocks_by_id, weigh, told_log):
    """Mark on each answer of the second look whether it is borne out ("sure"): by the headlines' own words, and by the
    reader, who found the alert it names at least as weighty. Only then it silences. The House's vote on the chip law was
    called a repeat of "bills up for House vote", in nearly the same words; the reader gave the one 4 and the other 1."""
    weight = {t["t"]: t.get("w", 1) for t in told_log or []}
    of = {e["id"]: e.get("weight", 1) for e in items}
    for e in items:
        v = (looks or {}).get(e["id"])
        if v:
            told = v["same"] or v["of"]
            v["sure"] = int(bool(told) and (weight.get(told, 1) if v["same"] else of.get(v["ofId"], 1)) >= e.get("weight", 1)
                            and notify.borne_out(bare_title(e["title"], e.get("source", "")), told, own_words(stocks_by_id.get(e["stockId"])), weigh))
    return looks


def verdict(looks, eid, rang):
    """Whether a headline rings after the second look: "" when it does, "again" when the event was told already or by a
    headline of this scan that rings, and the words bear it out. That nothing happened in a headline ("news": 0) does not
    silence it: in the exam that was said of the consumer price index and of Lutnick's hearing in the Senate too."""
    v = (looks or {}).get(eid)
    return "again" if v and v.get("sure") and (v["same"] or v.get("ofId") in rang) else ""


SLIPS_V = 3               # the rules of proof.py that the record in the state was made by: with other ones it starts anew
SLIPS_ON = False          # are the analyses read over at all? Not since Jan 2 2027: of the 8 corrections chosen that morning 6 were better and 2 changed what was
                          # no slip (none changed what is said), and the bar set the day before was four of five. What it did and its record are kept
SLIPS_LIVE = False        # and are the slips it finds mended on the page? It never came to that: a record first ("slips"), read by hand
SLIPS_A_SCAN = 3          # analyses read over in one call
SLIPS_KEEP = 200          # rows of the record


def proof_ask(system, items, room):
    got = ask_model(CLASSIFY_MODELS, system, json.dumps(items, ensure_ascii=False), max_tokens=room, models=2)
    if got:
        CALLS["slips"] = CALLS.get("slips", 0) + 1
    return got


def proof_theses(state, analysis, now):
    """Read over the analyses written since the last time, three a scan, for slips of writing: each is written down, and mended
    where it stands once SLIPS_LIVE is on. Returns True when there is something to save."""
    due = [sid for sid, a in analysis.items() if isinstance(a, dict) and a.get("source") == "model" and a.get("read") != SLIPS_V][:SLIPS_A_SCAN]
    lines = [(sid, f, i, x) for sid in due for f, xs in [("summary", [analysis[sid].get("summary")]), *((f, analysis[sid].get(f) or []) for f in ("bull", "bear", "watch"))]
             for i, x in enumerate(xs) if x]
    if not lines or CALLS.get("slips", 0) >= SLIPS_DAILY or OUTAGE["on"] \
            or (CLOCK["start"] and time.monotonic() - CLOCK["start"] > MODEL_SECONDS / 2):
        return False
    got = proof.texts([x for *_, x in lines], proof_ask)
    if got is None:
        return False
    for (sid, f, i, was), new in zip(lines, got[1]):
        if SLIPS_LIVE and new != was:
            analysis[sid][f] = new if f == "summary" else [new if n == i else x for n, x in enumerate(analysis[sid][f])]
    for sid in due:
        analysis[sid]["read"] = SLIPS_V
    rows = [dict({"at": iso(now), "s": lines[r["i"]][0], "f": f"{lines[r['i']][1]}.{lines[r['i']][2]}", "was": lines[r["i"]][3]}, **{k: v for k, v in r.items() if k != "i"}) for r in got[0]]
    state["slips"] = ((state.get("slips") or []) + rows)[-SLIPS_KEEP:]
    return True


SEARCH_TERMS_SYSTEM = """You help a news scanner not miss material news about one listed company.
Return only JSON: {"queries": [up to 4 short news-search phrases, English or Hebrew, that would find material news the
company name alone misses: main products, subsidiaries, big customers or programmes, current CEO or founder],
"aliases": [up to 4 distinctive names that, when they appear in a headline, almost surely mean this company: product or
brand names, a subsidiary, the CEO's full name. Never generic words],
"he": the company's name in Hebrew letters as Israeli newspapers write it (אנבידיה for Nvidia), or "" when they write it in Latin letters,
when you are not sure, or when the word also means something else (אפל is "dark", אמזון a river)}"""
GENERIC = {"stock", "stocks", "shares", "company", "bank", "ai", "chip", "chips", "defense", "airline", "israel", "the",
           "group", "systems", "technologies", "holdings", "industries", "inc", "ltd"}


def ai_search_terms(stock, recent):
    got = ask_model(THESIS_MODELS, SEARCH_TERMS_SYSTEM,
                    json.dumps({"company": stock.get("nameEn") or stock["name"], "hebrew_name": stock["name"],
                                "ticker": stock.get("ticker", ""), "status": stock.get("status", ""),
                                "recent_headlines": recent[:8]}, ensure_ascii=False), max_tokens=500)
    if not got:
        return None
    qs = [str(q).strip()[:60] for q in (got.get("queries") or []) if str(q).strip()][:4]
    al = [str(a).strip()[:40] for a in (got.get("aliases") or [])
          if len(str(a).strip()) >= 4 and str(a).strip().lower() not in GENERIC][:4]
    he = " ".join(str(got.get("he") or "").split())          # a stock added by its English name had no Hebrew headlines: Nvidia, until Jan 2 2027
    he = he if re.fullmatch(r"[א-ת][א-ת '\"׳״-]{4,29}", he) and not any(HEB_RE.search(m) for m in [stock.get("name") or "", *stock.get("match", [])]) else ""
    return dict({"queries": qs, "aliases": al}, **({"he": he} if he else {}))


MEND_SYSTEM = """You proofread short Hebrew texts about the stock market, written or translated by a machine. In each one "suspect" lists the words that a word list does not know, or that contain letters of another alphabet. Most are slips: a misspelled, cut or garbled word. Some are correct names or rare words.
For every item return "he": the same text with the slips corrected. Change nothing else: keep the wording, the names, the figures and the English words exactly as they are. Leave a suspect that is fine. "en" is the English headline the text belongs to, when there is one: use it to tell which word was meant.
Return only JSON: {"items":[{"i":0,"he":"..."}]}, one entry for every item."""
MEND_LIVE = True          # its corrections are used since Dec 28 2026. In the four days before it only wrote them down ("mended" in the
                          # state): 60, read over one by one. 58 were right or no worse than the slip, names among them; one took a
                          # sound word for a slip (now in hebrew.SOUND), one guessed another word, and the check turned that down
MEND_ITEMS = 14           # texts in one call
MEND_WAIT = 8             # so many texts are worth a call of their own when none of them is about to be sent
MENDED = []               # this run's corrections: [{"at", "was", "he"}], kept in the state so they can be read over


def mend_texts(slots, now):
    """Have the model correct the broken words of a few Hebrew texts, in place. slots: [(holder, key, English headline)].
    A correction that also changed something else is dropped. Returns the slots it answered on, or None."""
    slots = slots[:MEND_ITEMS]
    if not slots or CALLS.get("mend", 0) >= MEND_DAILY or OUTAGE["on"] \
            or (CLOCK["start"] and time.monotonic() - CLOCK["start"] > MODEL_SECONDS * (0.75 if MEND_LIVE else 0.5)):
        return None                     # like the second look: in a slow hour the message does not wait for it
    got = ask_model(CLASSIFY_MODELS, MEND_SYSTEM, json.dumps(
        [dict({"i": i, "he": holder[k], "suspect": hebrew.broken(holder[k])}, **({"en": clip(en, 200)} if en else {}))
         for i, (holder, k, en) in enumerate(slots)], ensure_ascii=False), max_tokens=4000, models=2)
    if not got:
        return None
    CALLS["mend"] = CALLS.get("mend", 0) + 1
    for item in got.get("items") or []:
        try:
            holder, k, _ = slots[int(item["i"])]
            was, new = holder[k], clean_he(str(item["he"]))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        fine = new != was and hebrew.kept_to_it(was, new)
        if fine and MEND_LIVE:
            holder[k] = new
        if new != was:
            MENDED.append({"at": iso(now), "was": clip(was, 300), "he": clip(new, 300), **({} if fine else {"dropped": 1})})
    return slots


def mend(events, analysis, urgent, state, now):
    """Look for broken words in what the model wrote in Hebrew and have them corrected: at once for a headline that may
    ring (urgent: their ids), otherwise when a few have gathered. Returns True when a company's analysis changed."""
    mark = lambda t: hashlib.sha1(t.encode()).hexdigest()[:10]
    book = "heOk" if MEND_LIVE else "heSeen"
    seen = list(state.get(book) or [])            # looked at before and left as they were: names, or a slip it did not mend
    skip, slots = set(seen), []
    bad = lambda t: isinstance(t, str) and hebrew.broken(t) and mark(t) not in skip
    for e in sorted((e for e in events if e.get("classifiedBy") == "model"), key=lambda e: e.get("foundAt") or e["at"], reverse=True):
        for f in ("titleHe", "summary", "effect"):
            if e.get(f) != e["title"] and not (f == "titleHe" and e.get("heBy")) and bad(e.get(f)):
                slots.append((e, f, "" if HEB_RE.search(e["title"]) else e["title"]))
    hurry = [s for s in slots if s[0]["id"] in urgent]
    slots = hurry + [s for s in slots if s[0]["id"] not in urgent]
    theses = [a for a in analysis.values() if isinstance(a, dict)]
    about = [(a, "summary", "") for a in theses if bad(a.get("summary"))]
    about += [(a[f], i, "") for a in theses for f in ("bull", "bear", "watch") for i, t in enumerate(a.get(f) or []) if bad(t)]
    slots = hurry + about + slots[len(hurry):]
    if not hurry and (len(slots) < MEND_WAIT or (MEND_LIVE and CALLS.get("mend", 0) >= MEND_DAILY - 2)):      # two calls are kept for alerts
        return False
    was = {id(h): json.dumps(h, ensure_ascii=False) for h, _, _ in about}
    done = mend_texts(slots, now)
    if done:
        state[book] = (seen + [mark(h[k]) for h, k, _ in done if hebrew.broken(h[k])])[-600:]
    return any(json.dumps(h, ensure_ascii=False) != was[id(h)] for h, _, _ in about)


# Headlines that tell how a matter ended or turned: a chief came back, a threat was lifted, a deal closed or fell through.
TURN_RE = re.compile(
    r"\b(?:returns? (?:as|to (?:the )?(?:helm|job|post|office))|(?:is|are|he.s|percent.?) back\b|back (?:as|at the helm|in charge)|reinstat\w*|revers(?:es|ed|al)|"
    r"walks? back|backs? (?:down|off|out)|call(?:s|ed)? off|cancel(?:s|ed|led)?|scraps?|scrapped|withdraws?|withdrew|withdrawn|"
    r"drops? (?:its |the )?(?:bid|suit|lawsuit|case|charges|plan)|halts?|halted|suspends?|suspended|averts?|averted|settles?|settled|settlement|"
    r"dismiss(?:es|ed)|resolv(?:es|ed)|overturn\w*|cleared of|completes?|completed|closes? (?:its |the )?(?:deal|acquisition|merger|purchase|sale|financing|offering)|"
    r"finali[sz]e[sd]?|becomes? law|takes effect|no longer|denies|denied)\b|"
    r"הוסר|בוטל|ביטל|חוזר לתפקיד|חזר לתפקיד|חזרה לתפקיד|הושלמ|השלימ|הסתיימ|הסתיים|הושג הסכם|הגיעו להסכ|נסוג|מתקפל|התקפל|הכחיש|מכחיש|נדחתה|"
    r"לא יהיו|לא יפוטרו|פשרה|נכנס לתוקף", re.I)
TURNS_FIRST = ("management", "legal", "deal", "contract", "dilution", "statement")       # the matters a company's case turns on
AIR_RE = re.compile(r"המרחב האווירי|טיסות|airspace|flights?\b", re.I)
THESIS_ROWS, THESIS_KIND, THESIS_TURNS = 24, 7, (8, 4)       # headlines a list holds, of one kind at most, and ends of matters: lately, before


def thesis_news(st, events, archive, stocks_by_id, now):
    """The headlines an analysis of one company rests on: its own of the last two weeks; its own weighty ones of the
    four months before that, a story once; how its matters ended or turned, by any weight; and of the general news only
    what pulls its sector one way.
    Until Dec 25 2026 it was two weeks of both together, up to 35. A small company with a quiet fortnight was then
    written about from the chip-export news: Aryt's analysis said the company had reported nothing lately, while the
    archive held the halving of its third-quarter sales, four orders and a payout of 16% of its value.
    Until Dec 31 the lists held the 16 weightiest and nothing else, and a matter's end is told in fewer and lighter
    headlines than its outbreak. That day's analyses said that Nvidia's founder had left (he was back since Nov 24, in a
    headline of weight 3) and that Bank Hapoalim's workers threatened to strike (lifted on Dec 27, three headlines of
    weight 2). An old story told again under a new date (past) is left out: what it tells is in the list by its own date."""
    sid, sector = st["id"], st.get("category")
    age = lambda e: (now - parse_iso(e["at"])).total_seconds() / 86400
    heft = lambda e: 4 if e["stockId"] == sid and big_dividend(sid, e["title"]) else e.get("weight", 1)
    order = lambda e: (heft(e), e.get("kind") not in ("opinion", "move", "recap"), e.get("quality", 0), e["at"])

    def once(rows, most, each=None, by=order):
        """The first by an order, each story once and no more than `each` of one kind, the newest first."""
        out, seen, kinds = [], [], {}
        for e in sorted(rows, key=by, reverse=True):
            w = story_words(e, stocks_by_id)
            if (each and kinds.get(e.get("rule"), 0) >= each) or any(
                    (e.get("story") and e.get("story") == o.get("story"))
                    or (abs((parse_iso(o["at"]) - parse_iso(e["at"])).days) <= 5 and same_story(w, x)) for o, x in seen):
                continue
            seen.append((e, w))
            out.append(e)
            kinds[e.get("rule")] = kinds.get(e.get("rule"), 0) + 1
            if len(out) >= most:
                break
        return sorted(out, key=lambda e: e["at"], reverse=True)

    def row(e, d=None):
        at = parse_iso(e["at"]).astimezone(IL)
        out = {"date": at.strftime("%Y-%m-%d %H:%M" if age(e) < THESIS_NEW_DAYS else "%Y-%m-%d"),
               "headline": e["title"], "kind": TYPE_LABELS.get(e.get("rule"), e.get("label")),
               "dir": e.get("dir", 0) if d is None else d, "weight": heft(e), "note": e.get("summary"), "source": e.get("source")}
        return {k: v for k, v in out.items() if v not in (None, "")}
    have = {e["id"] for e in events}
    own = [e for e in [*events, *(e for e in archive if e["id"] not in have)]
           if e["stockId"] == sid and e.get("subject") != 0 and heft(e) >= 2 and not e.get("past")]
    lean = lambda e: macro_lean(e, sector)
    broad = [e for e in events if e["stockId"] == "macro" and lean(e) and not e.get("past") and e.get("weight", 1) >= 3 and age(e) < THESIS_NEW_DAYS]
    turned = [e for e in own if age(e) < THESIS_OLD_DAYS and e.get("subject") != 1 and e.get("kind") not in ("opinion", "move", "recap")
              and TURN_RE.search(e["title"])]
    new = lambda e: age(e) < THESIS_NEW_DAYS
    first = lambda e: (e.get("rule") in TURNS_FIRST, e["at"])
    return {"turns": [row(e) for part, most in zip(([e for e in turned if new(e)], [e for e in turned if not new(e)]), THESIS_TURNS)
                      for e in once(part, most, by=first)],
            "own_recent": [row(e) for e in once([e for e in own if new(e)], THESIS_ROWS, THESIS_KIND)],
            "own_earlier": [row(e) for e in once([e for e in own if not new(e) and age(e) < THESIS_OLD_DAYS and e.get("kind") != "move"],
                                                 THESIS_ROWS, THESIS_KIND)],
            # a war fills the general news by itself: two of its headlines, and room for a law or an interest rate beside them. What an airline
            # must read first is that the sky is closed, though the strikes weigh more
            "general": [row(e, lean(e)) for e in sorted(once([e for e in broad if war.about(e["title"])], 2, by=lambda e: (
                                                            sector == "aviation" and bool(AIR_RE.search(e["title"])), *order(e)))
                                                        + once([e for e in broad if not war.about(e["title"])], 3), key=lambda e: e["at"], reverse=True)]}


def thesis_figures(f, price, currency):
    """What a company is worth and what is thought of it, from its key facts, in figures a sentence can carry."""
    f = f if isinstance(f, dict) else {}
    sign = money_of(currency)
    sane = lambda x: round(x, 1) if isinstance(x, (int, float)) and 0 < x < 300 else None
    out = {"profit_multiple": sane(f.get("pe")), "expected_profit_multiple": sane(f.get("fpe")), "analysts": f.get("analysts"),
           "analysts_target": f.get("target"), "analysts_say": f.get("rec"), "next_results": f.get("earnings")}
    if f.get("marketCap"):
        out["market_value"] = sign(f["marketCap"] / 1e9).replace(LRM, "") + " billion"
    r, fin = f.get("report") or {}, money_of("ILS" if str(f.get("finCurrency")).upper() == "ILS" else "USD")
    if r:
        big = lambda k: None if r.get(k) is None else fin(r[k] / 1e9).replace(LRM, "") + " billion"
        report = {"quarter_ended": r.get("q"), "sales_growth_from_a_year_before_pct": r.get("rev"), "profit_growth_from_a_year_before_pct": r.get("eps"),
                  "net_profit_pct_of_sales_12m": r.get("net"), "cash": big("cash"), "debt": big("debt")}
        out["last_report"] = {k: v for k, v in report.items() if v is not None}
    if price and f.get("target"):
        out["target_vs_price_pct"] = round(100 * (f["target"] / price - 1))
    if price and f.get("hi52"):
        out["below_year_high_pct"] = round(100 * (1 - price / f["hi52"]))
    return {k: v for k, v in out.items() if v not in (None, "")}


def daily_thesis(watch_stocks, stocks_out, events, forecasts, analysis, now, closes_by_id=None, archive=None, fund=None, began=None):
    """Once a day, ask the model for a full written analysis of each company. Returns True if anything changed.
    closes_by_id: each stock's daily closes without its dividends; archive: a function that loads the kept headlines; began: war_record."""
    if not llm_ready() or now.astimezone(IL).hour < 7:
        return False
    today = now.astimezone(IL).date().isoformat()
    out_by_id = {s["id"]: s for s in stocks_out}
    todo = []
    for st in watch_stocks:
        cur = analysis.get(st["id"]) or {}
        at = cur.get("updatedAt")
        redo = cur.get("v", 1) < (THESIS_V if st["id"] in THESIS_REDO else 1)          # 0: late_retell asked for it
        if at and parse_iso(at).astimezone(IL).date().isoformat() == today and not redo:
            continue
        if cur.get("source") == "claude" and at and (now - parse_iso(at)) < timedelta(days=CLAUDE_THESIS_DAYS):
            continue
        todo.append((at or "", st))
    kept = ((archive() if archive else None) or []) if todo else []
    by_id = {st["id"]: st for st in watch_stocks}
    changed = False
    for _, st in sorted(todo, key=lambda t: t[0])[:THESIS_MAX_PER_RUN]:
        o = out_by_id.get(st["id"], {})
        hist = [c for _, c in (closes_by_id or {}).get(st["id"], (None, []))[1]] or [h["p"] for h in o.get("history", [])]
        hist = [round(c, 2) for c in hist]
        stats = {}
        if len(hist) >= 2:
            stats = {"as_of": o.get("barDate"), "price": hist[-1], "currency": o.get("currency"), "change_1d_pct": o.get("changePct"),
                     "change_5d_pct": round((hist[-1] / hist[-6] - 1) * 100, 1) if len(hist) >= 6 else None,
                     "change_1m_pct": round((hist[-1] / hist[-22] - 1) * 100, 1) if len(hist) >= 22 else None,
                     "change_3m_pct": round((hist[-1] / hist[0] - 1) * 100, 1),
                     "low_3m": min(hist), "high_3m": max(hist)}
        done = [f for f in forecasts if f["stockId"] == st["id"] and f.get("outcome")]
        facts = {"company": st.get("nameEn") or st["name"], "name_he": st["name"], "sector": st.get("category"),
                 "status": st.get("status"), "status_note": st.get("statusNote", ""), "exchange": st.get("exchange", ""),
                 "today": today, "price_stats": stats, "sentiment": o.get("sentiment"),
                 "key_figures": thesis_figures((fund or {}).get(st["id"]), o.get("price"), o.get("currency")),
                 "dividends": [{"ex_day": x["d"], "pct_of_price": round(100 * (1 - x["k"]), 1)} for x in (o.get("divs") or [])[-3:]],
                 "coming": safe(dates_ahead.facts, now, st, st.get("category")) or [],
                 "short_term_forecast": o.get("forecast"),
                 "forecast_track_record": {"checked": len(done), "correct": sum(f["outcome"] == "correct" for f in done)},
                 **thesis_news(st, events, kept, by_id, now)}
        fight = safe(war_facts, began, st, o, now)
        if fight:
            facts["war"] = fight
        rule = THESIS_WAR_TRADED if o.get("barDate") else THESIS_WAR_PRIVATE
        got = ask_model(THESIS_MODELS, THESIS_SYSTEM.replace("- score: ", rule + "- score: ", 1) if fight else THESIS_SYSTEM,
                        json.dumps(facts, ensure_ascii=False), max_tokens=2800)
        if not got or not got.get("summary"):
            continue
        try:
            score = max(-100, min(100, int(got.get("score", 0))))
        except (TypeError, ValueError):
            score = 0
        # the same tidying the headline readings get: the analysis of Dec 21 for Bank Hapoalim carried Arabic letters
        points = lambda k: [x for x in (clean_he(str(x))[:300] for x in (got.get(k) or [])) if HEB_RE.search(x)][:4]       # a lesser model copies a headline
        analysis[st["id"]] = {"score": score, "summary": clean_he(str(got["summary"]))[:1500], "bull": points("bull"), "bear": points("bear"), "watch": points("watch"),
                              "now": [clean_he(str(x))[:200] for x in (got.get("now") if isinstance(got.get("now"), list) else [])][:6],
                              "updatedAt": iso(now), "source": "model", "v": THESIS_V, "by": LLM.get("model")}
        changed = True
    return changed


def tidy_theses(analysis):
    """The analyses kept go through clean_he and right_word in every scan, as the headlines do: a slip that is known today is put right in what was
    written yesterday. Returns True when a word changed."""
    changed = False
    for a in analysis.values():
        for k in ("summary", "bull", "bear", "watch") if isinstance(a, dict) and a.get("source") == "model" else ():
            was = a.get(k)
            new = [right_word(clean_he(str(x)), str(x)) for x in was] if isinstance(was, list) else right_word(clean_he(was), was) if isinstance(was, str) else was
            if new != was:
                a[k], changed = new, True
    return changed


LAST_ERROR = {}


def safe(fn, *args, default=None, through=()):
    """The function's answer, or the default when it fails. through: the errors its caller wants to see."""
    try:
        return fn(*args)
    except through:
        raise
    except Exception as exc:  # one broken source must not stop the scan
        told = ", ".join(str(a)[:80] if isinstance(a, (str, int, float)) else type(a).__name__ for a in args)      # the log is public, and the state is long
        print(f"[warn] {fn.__name__}({told}): {exc}")
        LAST_ERROR[fn.__name__] = f"{type(exc).__name__}: {exc}"[:160]
        return default


def big_dividend(sid, title):
    """How a headline is graded that names a dividend worth a good part of the company, or None. On Dec 17 2026 a
    court let Aryt pay out 212 million shekels, 16% of its value. The headline was found within minutes and stored at
    weight 1, and eight days later the drop on the ex-dividend day rang as a fall with no reason."""
    share = safe(dividends.declared, title, CAPS.get(sid), CAPS.get("fx"))
    if not share or share < dividends.BIG_SHARE:
        return None
    return {"rule": "dividend", "label": TYPE_LABELS["dividend"], "weight": 4, "dir": 0, "impact": impact_word(0),
            "summary": WHY_HE["dividend"], "norule": False,
            "effect": f"הדיבידנד הוא כ-{share:.0f}% משווי החברה. ביום האקס המחיר צפוי לרדת בערך בשיעור הזה, וזו לא ירידה: "
                      "הכסף מגיע למי שהחזיק במניה יום לפני כן."}


def build_event(stock, item, eid, q, via, now, rules, match, quality=None):
    """A headline from any source as an event, classified by the keyword rules until the model reads it."""
    is_macro = stock["id"] == "macro"
    title = item["title"]
    rule = match_rule(title, rules, match, stock.get("leaders", []))
    quality = source_quality(item.get("source", "")) if quality is None else quality
    weight = rule["weight"] if rule else 1
    direction = 0 if is_macro or not rule else rule["dir"]
    if rule and AMOUNT_RE.search(title):          # a deal measured in billions is more material
        weight = min(5, weight + 1)
    negated = bool(rule) and not is_macro and any(n in title.lower() for n in NEGATIONS) and rule["type"] not in ("management", "delay")
    if negated:
        direction, weight = 0, max(1, weight - 1)  # "denies / cancels / not": direction unclear
    url = item.get("url") or ""
    out = {
        "id": eid, "stockId": stock["id"], "at": iso(item["at"]),
        "type": "macro" if is_macro else (rule["type"] if rule and rule["type"] in ("analyst", "statement") else "news"),
        "q": q, "via": via, "foundAt": iso(now),
        "rule": rule["type"] if rule else "other", "label": rule["label"] if rule else "", "classifiedBy": "rules",
        "norule": rule is None,
        "title": title,
        "summary": (NEGATED_HE if negated else why_for(rule)) if rule else "",
        "impact": impact_word(direction), "dir": direction, "weight": weight, "quality": quality,
        "important": bool(rule) and weight >= 4 and quality >= 0.6 and not (rule["type"] == "statement" and direction == 0),
        "source": item.get("source", ""), "url": url if url.startswith("https://") else "",
    }
    big = None if is_macro or negated else big_dividend(stock["id"], title)
    if big:
        out.update(big, important=quality >= 0.6)
    snippet = clip(item.get("summary") or "", 240)       # the article's opening lines, for the model to read
    if len(snippet) >= 40 and snippet.lower()[:50] != title.lower()[:50]:
        out["snippet"] = snippet
    return out


def event_id(stock_id, title):
    return hashlib.sha1((stock_id + re.sub(r"\W+", "", title.lower())[:60]).encode()).hexdigest()[:16]


SOURCE_CAP = 10              # new items one extra source may add in one scan; the rest wait for the next
SOURCE_FIRST_HOURS = 3       # a source read for the first time brings only what is this fresh, not days of backlog
SOURCE_NAMES = dict({f["id"]: f["name"] for f in [*sources.FEEDS, *sources.SITES]}, finnhub="Finnhub", x="X")
FEED_TRIES, FEED_REST = 12, 6         # after so many refusals in a row, an hour of a trading day, a feed is asked again only every so many hours
SLOW_SCAN = 240                       # seconds: a scan that took longer is written down, with the sources that were slow in it
FEED_SECONDS = 30                     # and all of them together have so long to answer; twice in a row without an answer, and it rests as well


def cap_text(sid):
    """A company's market value as the model should read it, in the currency it is reported in."""
    cap = CAPS.get(sid)
    if not cap:
        return ""
    v, sign = cap
    return f"{sign}{v / 1e9:,.1f} billion" if v >= 1e9 else f"{sign}{v / 1e6:,.0f} million"


def extra_sources(stocks, known, now, book, today, hour, get=None, macro=None, wide=True):
    """Sources that are read whole rather than searched, and the ones that need a key: the feeds of sources.FEEDS
    (newspapers, trade press, press releases), Finnhub company news, posts on X. A headline
    another source already brought under the same title is not taken again; the same story under another title is grouped
    with it later, and the score counts a story once. macro: the list's entry for general news, for the feeds that bring it.
    wide: X too, which bills every post read. Returns (new candidates, ids to remember, state, status per source)."""
    book = dict(book or {})
    started = book.setdefault("started", {})          # source -> the day it was first read
    out, skip, status = [], [], {}
    get = get or (lambda url, headers=None, **kw: requests.get(url, headers=dict(UA, **(headers or {})), timeout=20, **kw))
    terms = {s["id"]: [m for m in s.get("match", []) if len(m) >= 3] for s in stocks}
    us = {s["id"]: s["ticker"].upper() for s in stocks
          if s.get("status") == "traded" and s.get("ticker") and "." not in s["ticker"]}

    def take(src, pairs, quality=None, shape=None):
        """pairs: (stock, item), newest first. Adds what is new, within the cap; returns how many."""
        first, n = src not in started, 0
        for st, it in sorted(pairs, key=lambda p: p[1]["at"], reverse=True):
            eid = event_id(st["id"], it["title"])
            if eid in known:
                continue
            if first and now - it["at"] > timedelta(hours=SOURCE_FIRST_HOURS):
                known.add(eid)                        # backlog from before the source was connected: not news
                skip.append(eid)
                continue
            if n >= SOURCE_CAP:
                continue                              # left unseen: the next scan takes it
            known.add(eid)
            match = [m.lower() for m in st.get("match", []) + st.get("leaders", [])]
            e = build_event(st, it, eid, "", src, now, MACRO_RULES if st["id"] == "macro" else COMPANY_RULES, match, quality)
            if st.get("sect"):
                e.update(sect=1, subject=1)
            if shape:
                shape(e)
            out.append(e)
            n += 1
        started.setdefault(src, today)
        rec = SEARCH["engines"].setdefault(src, {"items": 0, "new": 0})
        rec["items"] += len(pairs)
        rec["new"] += n
        return n

    fresh = lambda it: it.get("title") and it.get("at") is not None and now - timedelta(days=3) <= it["at"] <= now + timedelta(hours=1) and not NOT_NEWS_RE.search(it["title"])

    def about(feed, it):
        """The stocks of the list that an item of a feed is about."""
        text = it["title"] + (" " + it["summary"][:sources.LEAD] if feed.get("lead") else "")
        low = it["title"].lower()
        out_ = [s for s in stocks if ((feed.get("tickers") and us.get(s["id"]) in it["tickers"]) or sources.mentions(text, terms[s["id"]]))
                and not any(m.lower() in low for m in s.get("notMatch", []))]
        for s in stocks:
            b = SECTOR_NEWS.get((s.get("category"), side_of(s)))
            if b and s not in out_ and any(m in low for m in b["match"]) and not any(m in low for m in b["not"]):
                out_.append(dict(s, sect=1))
        return out_ + ([macro] if macro and feed.get("macro") and match_rule(it["title"], MACRO_RULES) else [])
    rest = book.setdefault("rest", {})                # feeds that refuse: {"n": times in a row, "until": when to ask again}
    shy = book["shy"] = {k: v for k, v in (book.get("shy") or {}).items() if v > iso(now)}      # feeds that refused once: for a day they are asked on the wide scans only, as all were until Jan 2 2027
    awake = [f for f in [*sources.FEEDS, *sources.SITES] if (rest.get(f["id"]) or {}).get("until", "") <= iso(now) and (wide or shy.get(f["id"], "") <= iso(now))]
    for f in sources.SITES:                           # what it brings from the day before is not backlog: the searches have most of it
        started.setdefault(f["id"], today)
    key = secret("FINNHUB_API_KEY")

    def finnhub():
        return [(s, it) for s in stocks if s["id"] in us
                for it in sources.finnhub_news(us[s["id"]], key, (now - timedelta(days=2)).date().isoformat(), now.date().isoformat(), get)
                if fresh(it) and sources.mentions(it["title"] + " " + it["summary"][:200], terms[s["id"]])]
    code = lambda exc: str(exc) if isinstance(exc, sources.SourceError) else type(exc).__name__
    whole = lambda f: [dict(it, summary="", tickers=set()) for it in fetch_news(f"site:{f['site']}", "he", None, True) or []] if f.get("site") else sources.fetch_feed(f, get)
    answers = sources.side_by_side({**{f["id"]: lambda f=f: whole(f) for f in awake}, **({"finnhub": finnhub} if key else {})}, FEED_SECONDS)
    for feed in [*sources.FEEDS, *sources.SITES]:
        fid, tired = feed["id"], rest.get(feed["id"]) or {}
        if feed not in awake:
            status[fid] = dict((book.get("status") or {}).get(fid) or {"s": "error"}, **({"rest": True} if tired.get("until", "") > iso(now) else {}))
            continue
        found, bad, took = answers.get(fid) or (None, sources.SourceError("slow"), FEED_SECONDS)
        try:
            if bad:
                raise bad
            items = [it for it in found if fresh(it)]
            pairs = [(s, dict(it, source=feed.get("source") or it.get("source") or "")) for it in items for s in about(feed, it)]
            status[fid] = {"s": "ok", "items": len(items), "new": take(fid, pairs, feed.get("quality"))}
            rest.pop(fid, None)
        except Exception as exc:                      # a feed that moved or refuses us is reported, not fatal
            status[fid] = {"s": "error", "why": code(exc)}
            k = tired.get("n", 0) + (1 if fid in answers else FEED_TRIES // 2)
            if status[fid]["why"] in ("HTTP 403", "HTTP 429"):          # it refused, and was not merely out of reach
                shy[fid] = iso(now + timedelta(hours=24))
            rest[fid] = dict({"n": k}, **({"until": iso(now + timedelta(hours=FEED_REST))} if k >= FEED_TRIES else {}))
        if took >= 5:
            status[fid]["sec"] = took
    if not key:
        status["finnhub"] = {"s": "no-key"}
    else:
        pairs, bad, took = answers.get("finnhub") or (None, sources.SourceError("slow"), FEED_SECONDS)
        status["finnhub"] = {"s": "error", "why": code(bad)} if bad else {"s": "ok", "items": len(pairs), "new": take("finnhub", pairs)}
        if took >= 5:
            status["finnhub"]["sec"] = took
    token = secret("X_BEARER_TOKEN")
    xb = book.setdefault("x", {})
    if not token:
        status["x"] = {"s": "no-key"}
    elif hour >= 7 and wide:                          # X bills every post read: not through the night, and not on every scan
        def statement(e):                             # what a company or its leader says in public is a statement
            if e["norule"]:
                e.update(rule="statement", label=TYPE_LABELS["statement"], type="statement", weight=2, norule=False)
        pairs, fatal = [], ""
        for s, handle in [(s, h) for s in stocks for h in s.get("x", [])]:
            try:
                pairs += [(s, it) for it in sources.x_posts(handle, xb, token, get, today) if fresh(it)]
            except Exception as exc:
                if handle.lower() in xb.get("bad", {}):
                    continue                          # this account only: the others are still read
                fatal = str(exc) if isinstance(exc, sources.SourceError) else type(exc).__name__
                break                                 # the token or the service: no point asking for the rest
        n = take("x", pairs, 1.0, statement)
        handles = {h.lower() for s in stocks for h in s.get("x", [])}
        status["x"] = {"s": "error" if fatal else "ok", "new": n, "used": xb.get("used", 0), "why": fatal,
                       "accounts": {h: v["name"] for h, v in xb.get("ids", {}).items() if h in handles},
                       "bad": {h: v["why"] for h, v in xb.get("bad", {}).items() if h in handles}}
    elif book.get("status", {}).get("x"):
        status["x"] = book["status"]["x"]            # until then the last reading stands
    book["status"] = status
    return out, skip, book, status


def fetch_halts():
    get = lambda url, headers=None, **kw: requests.get(url, headers=dict(UA, **(headers or {})), timeout=15, **kw)
    rows, bad, _ = sources.side_by_side({"halts": lambda: sources.halts(get)}, 20).get("halts") or (None, sources.SourceError("slow"), 20)
    if bad:
        raise bad
    return rows


HALT_FRESH = timedelta(hours=2)       # a halt first seen later than this is no alert
HALTS_A_DAY = 2                       # alerts on the halts of one stock in a day; a jumpy small stock may be halted ten times


def halt_alerts(rows, book, stocks, now):
    """What to tell of the halts of trading in the watched American stocks (rows: sources.halts): one alert when a halt is
    seen, and one when the hour trading resumes becomes known, unless it was there from the start. The halt of a company
    about to publish something comes before the news itself. Returns (alerts, the book to keep)."""
    book, out = dict(book or {}), []
    mine = {st["ticker"].upper(): st for st in stocks if st.get("ticker") and "." not in st["ticker"] and not st.get("muted")}
    il = lambda t: f"{t.astimezone(notify.IL):%H:%M}"
    for h in sorted(rows or [], key=lambda h: h["at"]):
        st = mine.get(h["ticker"])
        if not st or now - h["at"] > timedelta(hours=20) or h["at"] > now + timedelta(hours=1):
            continue
        key = f"{h['ticker']}|{iso(h['at'])}"
        rec = book.get(key)
        back = f"המסחר יתחדש ב-{il(h['back'])}." if h["back"] else ""
        if rec is None:
            today = sum(k.startswith(h["ticker"] + "|") and v.get("told") and now - parse_iso(k.split("|")[1]) < timedelta(hours=20) for k, v in book.items())
            tell = now - h["at"] <= HALT_FRESH and today < HALTS_A_DAY
            book[key] = {"back": iso(h["back"]) if h["back"] else None, "told": tell}
            if tell:
                why = sources.HALT_WHY.get(h["why"])
                out.append("\n".join(x for x in [f"⏸️ <b>{esc(st['name'])}</b>: המסחר במניה הופסק בניו יורק ב-{il(h['at'])}",
                                                 "הסיבה שהבורסה רשמה: " + (why + f" ({esc(h['why'])})" if why else f"קוד {esc(h['why'] or 'לא ידוע')}"), back] if x))
        elif h["back"] and not rec.get("back"):
            rec["back"] = iso(h["back"])
            if rec.get("told") and h["back"] > now - timedelta(minutes=30):
                out.append(f"▶️ <b>{esc(st['name'])}</b>: {back}")
    return out, {k: book[k] for k in sorted(book, key=lambda k: k.split("|")[1])[-40:]}


# ---- core logic ------------------------------------------------------------
def queries_for(stock, full, extra, ai=(), qstats=None, scan_n=0):
    """Search phrases for one stock. The first is used every run; the rest every third run. A phrase that
    has run 30 times without finding anything relevant is tried only every fourth wide scan."""
    base = list(stock.get("queries", []))
    if stock["id"] == "macro":
        return base if full else base[:2]
    leaders = list(stock.get("leaders", []))
    generic = [f"{stock.get('nameEn') or stock['name']} CEO", f"מנכ\"ל {stock['name']}"]
    wide = base[1:] + leaders + generic + list(ai) if full else []
    if qstats is not None:
        def useful(q):
            runs, hits = (qstats.get(f"{stock['id']}|{q}") or [0, 0])[:2]
            return hits > 0 or runs < 30 or (scan_n // 3) % 4 == 0
        wide = [q for q in wide if useful(q)]
    qs = base[:1] + wide + list(extra)
    seen, out = set(), []
    for q in qs:
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out


def names_it(title, terms, ticker=""):
    """Does a headline name the company? terms: what it is called, each as a word of its own: until Jan 2 2027 three letters inside
    another word were enough, and "Amazon CEO says the Mamdani-backed delivery bill..." was given to AMD. ticker: counts by itself in
    capitals and from four letters on ("KTOS Rises 8%"); a shorter one is a word too often."""
    return sources.mentions(title, terms) or bool(len(ticker or "") >= 4 and re.search(rf"(?<![A-Za-z]){re.escape(ticker)}(?![A-Za-z])", title or ""))


# What moves a whole sector often does not name the company. On Dec 15 2026 the five big banks in Tel Aviv fell by 2.5 to 3.3 percent
# and on Dec 29 they rose by 1.1 to 2.1, while their index stood nearly still, and both times the owner was told of Hapoalim that no
# reason was found: the bot knew of no other bank, and read only headlines with Hapoalim in them. So for a sector of which
# the list holds too little, these are searched and read as well, and the others' moves are looked up when a stock of it jumps.
SECTOR_NEWS = {("banks", ".TA"): {"queries": ["מניות הבנקים", "מדד הבנקים", "מס הבנקים"], "match": ["הבנקים"],
                                  "not": ["בנקים מרכזיים", "הבנקים המרכזיים", "הבנקים האמריק", "הבנקים בארה", "הבנקים בארצות", "הבנקים באירופה", "וול סטריט"]}}
KIN = {("banks", ".TA"): {"LUMI.TA": "לאומי", "DSCT.TA": "דיסקונט", "MZTF.TA": "מזרחי טפחות", "FIBI.TA": "הבינלאומי"}}
side_of = lambda st: ".TA" if (st.get("ticker") or "").endswith(".TA") else ""


def kin_moves(st, bar):
    """[(name, change in percent, ticker)] of companies like this one that are not on the list, on the session of that day."""
    out = []
    for t, name in KIN.get((st.get("category"), side_of(st)), {}).items():
        got = safe(fetch_prices, t)
        if not got or len(got[0]) < 2:
            continue
        div = 100.0 if got[1] in ("ILA", "ILa") else 1.0
        closes = merge_bars([(aware(a), c / div) for a, c in got[0]], [(aware(a), c / div) for a, c in (got[2] if len(got) > 2 else [])], None)
        closes, _ = safe(dividends.adjust, closes, {d: a / div for d, a in (got[4] if len(got) > 4 else {}).items()}, default=(closes, []))
        if closes[-1][0].date().isoformat() == bar:
            out.append((name, round((closes[-1][1] / closes[-2][1] - 1) * 100, 2), t))
    return out


def collect_events(stock, known_ids, now, full=True, extra=(), ai=None, qstats=None, scan_n=0, sector=False):
    """New headlines for one stock (or the macro pseudo-stock), classified. Google News runs every scan;
    on wide scans Bing News and Yahoo Finance's ticker feed are searched too. sector: also those on its whole sector (SECTOR_NEWS)."""
    is_macro = stock["id"] == "macro"
    rules = MACRO_RULES if is_macro else COMPANY_RULES
    ai = ai or {}
    match = [m.lower() for m in stock.get("match", []) + stock.get("leaders", []) + list(ai.get("aliases", [])) + [ai.get("he")] if m]
    # headlines usually name a leader by surname only; short surnames would match unrelated words
    match += [n.split()[-1].lower() for n in stock.get("leaders", []) if len(n.split()[-1]) >= 5]
    if stock.get("display") and len(stock["display"]) >= 3:
        match.append(f"({stock['display'].lower()})")
    skip = [m.lower() for m in stock.get("notMatch", [])]   # a namesake company ("אלביט הדמיה")
    new = []
    qs = queries_for(stock, full, extra, [*ai.get("queries", []), *([ai["he"]] if ai.get("he") else [])], qstats, scan_n)
    jobs = [("google", q) for q in qs]
    if stock.get("focus") and not is_macro:     # the last day alone, in each language, every scan
        en = next((q for q in qs if not re.search(r"[֐-׿]", q)), None)
        he = next((q for q in qs if re.search(r"[֐-׿]", q)), None)
        jobs += [("google-day", q) for q in (en, he) if q]
    if full and not is_macro:
        he = next((q for q in qs if re.search(r"[֐-׿]", q)), None)
        jobs += [("bing", q) for q in dict.fromkeys([qs[0], he]) if q]
        if stock.get("ticker"):
            jobs.append(("yahoo", stock["ticker"]))
    branch = SECTOR_NEWS.get((stock.get("category"), side_of(stock))) if sector else None
    jobs += [("sector", q) for q in branch["queries"]] if branch else []
    for engine, q in jobs:
        if time.monotonic() > SEARCH.get("until", float("inf")):
            SEARCH["cut"] = SEARCH.get("cut") or stock["id"]
            break
        lang = "he" if re.search(r"[֐-׿]", q) else "en"
        what = {"google": (fetch_news, q, lang), "sector": (fetch_news, q, lang), "google-day": (fetch_news, q, lang, None, True), "bing": (fetch_bing, q, lang)}.get(engine, (fetch_yahoo, q))
        try:
            items = safe(*what, default=[], through=net.Late) or []
        except net.Late:                            # no answer in time is not a search that found nothing: it is made again in the next scan
            SEARCH["cut"] = SEARCH.get("cut") or stock["id"]
            continue
        whole = engine == "sector"                  # found by its sector's name, not by its own
        engine = "google" if whole else engine.split("-")[0]
        by, out_ = (branch["match"], branch["not"]) if whole else (match, skip)
        st_e = SEARCH["engines"].setdefault(engine, {"items": 0, "new": 0})
        st_e["items"] += len(items)
        qkey = f"{stock['id']}|{q}"
        qrec = SEARCH["queries"].setdefault(qkey, [0, 0])
        qrec[0] += 1
        for item in items:
            title = item["title"]
            if not title or (now - item["at"]) > timedelta(days=3) or NOT_NEWS_RE.search(title):
                continue
            if by and not (any(m in title.lower() for m in by) if whole else names_it(title, by, stock.get("display"))):
                continue
            if out_ and any(m in title.lower() for m in out_):
                continue
            eid = event_id(stock["id"], title)
            if eid in known_ids:
                continue
            known_ids.add(eid)
            st_e["new"] += 1
            qrec[1] += 1
            new.append(build_event(stock, item, eid, q, engine, now, rules, match))
            if whole and not names_it(title, match):
                new[-1].update(sect=1, subject=1)
    return new


def learned_mult(weights, kind):
    """How much a signal type counts, from its own track record (1.0 until there is enough of one)."""
    w = (weights or {}).get(kind) or {}
    n = w.get("n", 0)
    if not n:
        return 1.0
    # a few calls say little: start from "as good as a coin" worth ten calls and move as the record grows.
    # A signal that keeps missing fades all the way to nothing; there is no floor that keeps it pushing.
    post = (w.get("ok", 0) + 5) / (n + 10)
    return max(0.0, min(1.4, 1 + (post - 0.5) * 2))


ADJ = {}          # per-stock signal multipliers written by post-mortems of confident misses


ADJ_MIN_CASES = 3   # post-mortems of the same stock and signal that must agree before its weight moves
ADJ_VOTES = {}      # "stock|signal" -> how many post-mortems said raise (+) or lower (-) since the last change


def adj_mult(sid, kind):
    return (ADJ.get(sid) or {}).get(kind, 1.0)


HORIZON_SPAN = {"days": 1.0, "weeks": 2.5, "months": 5.0}   # how much slower news of each horizon fades
# What kind of headline it is decides how much it can say about tomorrow. A report of a move that already
# happened explains the price, it does not predict it; an opinion is one voice; only a new fact is news.
KIND_MULT = {"fact": 1.0, "plan": 0.8, "opinion": 0.5, "move": 0.2, "recap": 0.2}
SUBJECT_MULT = {2: 1.0, 1: 0.6, 0: 0.2}                     # the company is the story, shares it, or is only mentioned
CAPS = {}                                                   # stock id -> (market value, currency sign), set each run
SIZE_MULT = {0: 0.3, 1: 0.7, 2: 1.0, 3: 1.4}                # the model's estimate of how big the effect is


def macro_lean(e, category):
    """Which way a general news item pulls one category of stocks: -1, 0 or 1. As the reader marked it, or by its rule; but the fighting itself pulls
    a bank neither way, whatever the reader marked (war.no_side)."""
    if war.no_side(e.get("title"), category):
        return 0
    if "effects" in e:
        return e["effects"].get(category, 0)
    rule = next((r for r in MACRO_RULES if r["label"] == e.get("label")), None)
    return rule["effect"].get(category, 0) if rule else 0


def score_stock(stock, events, change_pct, momentum_pct, sentiment, now, weights=None, params=None, market_pct=None,
                thesis=None):
    """Weighted, time-decayed sum of signals. Returns (score, reasons, dominant signal type)."""
    P = params or PARAMS
    parts = []
    for e in events:
        if e["stockId"] == stock["id"]:
            d = e.get("dir", 0)
        elif e["stockId"] == "macro":
            d = macro_lean(e, stock.get("category"))
        else:
            continue
        if not d:
            continue
        age = (now - parse_iso(e["at"])).total_seconds() / 86400
        span = HORIZON_SPAN.get(e.get("horizon"), 1.0)
        if age > 10 * span or age < 0:
            continue
        kind = e.get("rule") or "other"
        learned = learned_mult(weights, kind)
        if e["stockId"] != "macro":     # blend the forecast record with how prices really reacted to such news
            learned = (learned + reaction_mult(e["stockId"], kind)) / 2 * source_mult(e.get("source"))
        val = (d * e.get("weight", 1) * e.get("quality", DEFAULT_QUALITY) * 0.5 ** (age / (P["half_life"] * span))
               * learned * SIZE_MULT.get(e.get("size"), 1.0) * adj_mult(stock["id"], kind)
               * KIND_MULT.get(e.get("kind"), 1.0) * SUBJECT_MULT.get(e.get("subject"), 1.0))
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
        reasons.append(f"מומנטום 5 ימים {pct(momentum_pct)}")
    if thesis is not None:         # the full written analysis is a slow background lean, not a daily trigger
        score += max(-1.0, min(1.0, thesis / 100)) * 0.8 * learned_mult(weights, "thesis")
        if abs(thesis) >= 40:
            reasons.append("הניתוח המלא נוטה " + ("לחיוב" if thesis > 0 else "לשלילה"))
    if market_pct is not None:     # most stocks move with their market; the learned weight decides how much
        mk = max(-1.0, min(1.0, market_pct / 3.0)) * 0.5 * learned_mult(weights, "market")
        score += mk
        if abs(market_pct) >= 1.5:
            reasons.append(f"מגמת השוק 5 ימים {pct(market_pct)}")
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


REACT = {}        # learned price reactions, set at the start of each run (see update_reactions)
BENCH = {".TA": "^TA125.TA", "": "^GSPC"}   # market index each stock's moves are measured against
REACT_MIN = 6            # cases of one kind before its learned reaction is used


MARKET_OPEN = {".TA": (IL, 9, 45), "": (ZoneInfo("America/New_York"), 9, 30)}
# When each market's session ends, on its own clock, so summer time takes care of itself. Tel Aviv has traded
# a short Friday since January 2026 (shares stop at 13:50).
MARKET_CLOSE = {".TA": (IL, 17, 25), "": (ZoneInfo("America/New_York"), 16, 0)}
TA_FRIDAY_CLOSE = (13, 50)
# Minutes after the close before a day's bar is taken as final. The price feed runs about a quarter of an hour
# behind and the closing auction prints last. Until Dec 19 calls were judged at 17:00 in Tel Aviv, 25 minutes
# before the close, and in the closing minute itself in New York: 29 of 106 next-day calls were judged against
# a price more than 0.05% (and up to 3%) away from the official close.
SETTLE_MIN = 35
JUDGE_V = 3
EXDIV = {}               # stock id -> the dividends taken out of its closes (dividends.adjust), set on every scan


def _close_time(t, suffix):
    tz, hh, mm = MARKET_CLOSE[suffix]
    if suffix == ".TA" and t.weekday() == 4:
        hh, mm = TA_FRIDAY_CLOSE
    elif not suffix:
        hh = outside.close_hour(t.date())       # the eves of holidays end at 13:00 in New York
    return datetime(t.year, t.month, t.day, hh, mm, tzinfo=tz)


def _settled_time(t, suffix):
    return _close_time(t, suffix) + timedelta(minutes=SETTLE_MIN)


def _open_time(t, suffix):
    tz, hh, mm = MARKET_OPEN[suffix]
    return datetime(t.year, t.month, t.day, hh, mm, tzinfo=tz)


def merge_bars(closes, intraday, seen):
    """The daily series sometimes arrives without the latest finished session (seen on Tel Aviv stocks before
    the next open). Fill such holes from the bars earlier scans saw and from the 15-minute series, so a
    forecast is never made from, or judged against, a session older than the real last one."""
    if not closes:
        return closes
    tz, stamp = closes[-1][0].tzinfo, closes[-1][0]
    have = {t.date() for t, _ in closes}
    first = closes[0][0].date()
    extra = {}
    for t, c in intraday:
        day = t.astimezone(tz).date()
        if day not in have:
            extra[day] = c                      # the last 15-minute price of that session
    for d, c in (seen or {}).items():
        day = datetime.fromisoformat(d).date()
        if day not in have and day > first:
            extra[day] = c                      # a daily bar seen earlier beats the 15-minute price
    if not extra:
        return closes
    # the new stamps are copies of a real one with the date changed, so they carry the feed's own time zone
    filled = closes + [(stamp.replace(year=d.year, month=d.month, day=d.day), c) for d, c in extra.items()]
    return sorted(filled, key=lambda b: (b[0].date(), b[0].utcoffset() or timedelta(0)))


def judge_window(f, closes, suffix, now):
    """The two prices a forecast is judged between: (reference price, its session, target close, its session),
    or None until the target session has closed. The target is the first session that opens after the call
    was made (the h-th for longer horizons); the reference is the close just before it, or the price recorded
    with the call when that earlier session had not closed yet."""
    made = parse_iso(f["at"])
    h = int(f.get("horizonDays") or 1)
    idx = [i for i, (t, _) in enumerate(closes)
           if _open_time(t, suffix) > made and (not f.get("barDate") or t.date().isoformat() > f["barDate"])]
    if len(idx) < h or idx[0] == 0:
        return None
    t2, p2 = closes[idx[h - 1]]
    if _settled_time(t2, suffix) > now:
        return None
    t1, p1 = closes[idx[0] - 1]
    live = _close_time(t1, suffix) > made and f.get("priceAt")
    ref = f["priceAt"] * dividends.factor(EXDIV.get(f["stockId"], ()), t1.date().isoformat()) if live else p1
    if not live and idx[0] >= 2:               # the move of the session before the call, for the naive baseline
        f["chg"] = round((p1 / closes[idx[0] - 2][1] - 1) * 100, 2)
    return ref, t1.date().isoformat(), p2, t2.date().isoformat()


def grade_extras(f, ref, price, h):
    """Two more grades on a judged call: was the direction the news named right (also when habit made the
    official call), and how far the price went from where one could actually have bought to the close."""
    if "newsDir" in f and f["newsDir"]:
        f["newsOk"] = bool(_outcome(f["newsDir"], (price / ref - 1) * 100, h))
    if "lo" in f:                                  # the range it was given with (ranges.py): did the close fall inside?
        f["in"] = bool(f["lo"] <= round((price / ref - 1) * 100, 2) <= f["hi"])
    if f.get("fillPrice"):
        k = dividends.factor(EXDIV.get(f["stockId"], ()), f["fillAt"][:10]) if f.get("fillAt") else 1.0
        f["trd"] = round((price / (f["fillPrice"] * k) - 1) * 100, 2)


def _outcome(direction, chg, h):
    band = 0.5 if h == 1 else 1.0
    return chg > band if direction == "up" else chg < -band if direction == "down" else abs(chg) <= 1.5 * h ** 0.5


def drop_duplicates(forecasts):
    """One judged call per stock, horizon and target session: the latest one made. Removes the others in place."""
    best = {}
    for f in forecasts:
        if f.get("targetDate"):
            k = (f["stockId"], int(f.get("horizonDays") or 1), f["targetDate"])
            if k not in best or f["at"] > best[k]["at"]:
                best[k] = f
    drop = [f for f in forecasts if f.get("targetDate")
            and best[(f["stockId"], int(f.get("horizonDays") or 1), f["targetDate"])] is not f]
    for f in drop:
        forecasts.remove(f)
    return len(drop)


def rebuild_weights(forecasts, weights):
    """The record of each deciding signal, recounted from the judged calls."""
    bands = {k: v.get("band") for k, v in weights.items()}
    weights.clear()
    for f in forecasts:
        if f.get("outcome") and int(f.get("horizonDays") or 1) == 1 and news_dir(f):
            w = weights.setdefault(f.get("signal") or "other", {"n": 0, "ok": 0})
            w["n"] += 1
            w["ok"] += bool(news_ok(f))
    for k, w in weights.items():
        if bands.get(k):
            w["band"] = bands[k]


def rejudge(forecasts, bars, weights, lessons, now):
    """One-time repair: judge every recorded call again by the corrected rule, drop duplicates, and take back
    what was learned from wrong verdicts. Returns (verdicts changed, duplicates dropped, lessons withdrawn)."""
    changed = 0
    for f in forecasts:
        if not f.get("outcome") or f["stockId"] not in bars:
            continue
        suffix, closes = bars[f["stockId"]]
        w = judge_window(f, closes, suffix, now)
        old = (f["outcome"], f.get("priceAfter"))
        if not w:                               # its real target session has not closed yet: open again
            for k in ("outcome", "priceAfter", "resolvedAt", "targetDate"):
                f.pop(k, None)
            f["outcome"] = None
            changed += 1
            continue
        ref, ref_date, price, target = w
        h = int(f.get("horizonDays") or 1)
        ok = _outcome(f["dir"], (price / ref - 1) * 100, h)
        f.update(outcome="correct" if ok else "wrong", priceAt=round(ref, 2), barDate=ref_date,
                 priceAfter=round(price, 2), targetDate=target)
        grade_extras(f, ref, price, h)
        changed += old != (f["outcome"], f["priceAfter"])
    dups = drop_duplicates(forecasts)
    rebuild_weights(forecasts, weights)
    still_wrong = {f["id"] for f in forecasts if f.get("outcome") == "wrong"}
    gone = [l for l in lessons if l["id"].startswith("l-miss-") and l["id"][7:] not in still_wrong]
    for l in gone:
        lessons.remove(l)
        if not any(x["id"].startswith("l-miss-") and x.get("stockId") == l.get("stockId") for x in lessons):
            ADJ.pop(l.get("stockId"), None)
    return changed, dups, len(gone)


def settle_closes(forecasts, bars, weights, now):
    """Bring every judged call to the official close of its target session: the price it was judged against may
    have been taken before the session ended. Returns (prices corrected, verdicts changed). A call whose session
    is not in the bars any more is left as it is."""
    fixed = flipped = 0
    for f in forecasts:
        if not f.get("outcome") or f["stockId"] not in bars:
            continue
        suffix, closes = bars[f["stockId"]]
        w = judge_window(dict(f), closes, suffix, now)
        if not w or w[3] != f.get("targetDate"):
            continue
        ref, ref_date, price, _ = w
        h = int(f.get("horizonDays") or 1)
        if round(price, 2) == f.get("priceAfter") and round(ref, 2) == f.get("priceAt"):
            continue
        verdict = "correct" if _outcome(f["dir"], (price / ref - 1) * 100, h) else "wrong"
        flipped += verdict != f["outcome"]
        fixed += 1
        f.update(outcome=verdict, priceAt=round(ref, 2), barDate=ref_date, priceAfter=round(price, 2))
        grade_extras(f, ref, price, h)
    if flipped:
        rebuild_weights(forecasts, weights)
    return fixed, flipped


def paid_between(sid, ref_date, target):
    """The dividends a share gave up after one close and up to another: they are no part of a forecast's miss or hit."""
    return sum(x["a"] for x in EXDIV.get(sid, ()) if ref_date < x["bar"] <= target)


def amend_dividends(forecasts, bars, weights, now):
    """Judge again the calls whose sessions had a dividend in them that was not known when they were judged. Until Dec
    25 none was: "down" on Aryt was marked right on a day it rose 2.5%. Returns (calls amended, verdicts changed)."""
    done = flipped = 0
    for f in forecasts:
        if not f.get("outcome") or f["stockId"] not in bars or not f.get("targetDate") or not f.get("barDate"):
            continue
        paid = paid_between(f["stockId"], f["barDate"], f["targetDate"])
        if not paid or abs(paid - f.get("div", 0)) <= 0.02 * paid:
            continue
        suffix, closes = bars[f["stockId"]]
        w = judge_window(dict(f), closes, suffix, now)
        if not w or w[3] != f["targetDate"]:
            continue
        ref, ref_date, price, _ = w
        h = int(f.get("horizonDays") or 1)
        verdict = "correct" if _outcome(f["dir"], (price / ref - 1) * 100, h) else "wrong"
        flipped += verdict != f["outcome"]
        done += 1
        f.update(outcome=verdict, priceAt=round(ref, 2), barDate=ref_date, priceAfter=round(price, 2), div=round(paid, 3))
        grade_extras(f, ref, price, h)
    if flipped:
        rebuild_weights(forecasts, weights)
    return done, flipped


def _stat_add(bucket, key, signed, move):
    """n counts every case (for the typical size of the move); dir, hit and opp count only news that named a
    direction: how many, how many times the price went that way, how many times the other way."""
    b = bucket.setdefault(key, {"n": 0, "dir": 0, "hit": 0, "opp": 0, "sum": 0.0, "abs": 0.0})
    b["n"] += 1
    b["abs"] = round(b["abs"] + abs(move), 3)
    if signed is not None:
        b["dir"] = b.get("dir", 0) + 1
        b["hit"] += int(signed > 0.15)
        b["opp"] = b.get("opp", 0) + int(signed < -0.15)
        b["sum"] = round(b["sum"] + signed, 3)


def hit_rate(st, prior=10):
    """Of the times the price moved after such news, how often it moved the news's way: shrunk toward a coin
    by `prior` imaginary cases, so a handful of cases cannot swing it. Returns (rate, decided cases)."""
    decided = st.get("hit", 0) + st.get("opp", 0)
    return (st.get("hit", 0) + prior / 2) / (decided + prior), decided


def update_reactions(events, hist_by_id, bench, react, now):
    """Measure how each stock actually moved after each piece of news, against the market index.
    One story counts once per stock, kind, direction and day, however many outlets reported it.
    The totals are kept forever; the per-event numbers are shown next to the headline."""
    counted = set(react.setdefault("counted", []))
    added = 0
    for e in events:
        sid = e["stockId"]
        if sid == "macro" or sid not in hist_by_id or (e.get("react") or {}).get("final"):
            continue
        ticker, closes = hist_by_id[sid]
        suffix = ".TA" if ticker.endswith(".TA") else ""
        at = parse_iso(e["at"])
        before = [(t, c) for t, c in closes if _close_time(t, suffix) <= at]
        after = [(t, c) for t, c in closes if _close_time(t, suffix) > at and _settled_time(t, suffix) <= now]
        if not before or not after:
            continue
        b_t, base = before[-1]
        mk = bench.get(BENCH[suffix]) or {}

        def ret(t2, c2):
            r = (c2 / base - 1) * 100
            m0, m1 = mk.get(b_t.date().isoformat()), mk.get(t2.date().isoformat())
            return (r - (m1 / m0 - 1) * 100, True) if m0 and m1 else (r, False)

        d1, adj = ret(*after[0])
        rec = {"d1": round(d1, 2), "adj": adj}
        if len(after) >= 2:
            # the first close after the news already holds the announcement move. What a call made the next
            # morning can still catch is the session after it: measured apart, from that close on.
            t1, c1 = after[0]
            t2, c2 = after[1]
            m1, m2 = mk.get(t1.date().isoformat()), mk.get(t2.date().isoformat())
            rec["c1"] = round((c2 / c1 - 1) * 100 - ((m2 / m1 - 1) * 100 if m1 and m2 else 0.0), 2)
        if len(after) >= 3:
            rec["d3"] = round(ret(*after[2])[0], 2)
            rec["final"] = True
        e["react"] = rec
        kind, d = e.get("rule") or "other", e.get("dir", 0)
        story = f"{sid}|{kind}|{d}|{after[0][0].date().isoformat()}"
        for horizon, val in (("d1", rec["d1"]), ("d3", rec.get("d3")), ("c1", rec.get("c1"))):
            if val is None or f"{story}|{horizon}" in counted:
                continue
            counted.add(f"{story}|{horizon}")
            signed = d * val if d else None
            tag = {"d1": "", "d3": "3", "c1": "C"}[horizon]
            _stat_add(react.setdefault("byType" + tag, {}), kind, signed, val)
            _stat_add(react.setdefault("byStock" + tag, {}).setdefault(sid, {}), kind, signed, val)
            if horizon == "d1":
                _stat_add(react.setdefault("bySource", {}), e.get("source") or "?", signed, val)
                if e.get("classifiedBy"):
                    _stat_add(react.setdefault("byReader", {}), e["classifiedBy"], signed, val)
                added += 1
    react["counted"] = sorted(counted)[-6000:]
    return added


REACT_ARCH = {}   # the same tallies from the whole archive (years of bars, backfilled headlines), set each run


def reaction_for(sid, kind, horizon=""):
    """The learned reaction to one kind of news: for this stock when it has enough cases, otherwise for all.
    For the session after the announcement ("C") the larger of the live tally and the archive's is used."""
    if horizon == "C":
        cands = [x for x in (REACT_ARCH.get(kind), (REACT.get("byTypeC") or {}).get(kind)) if x]
        best = max(cands, key=lambda x: x.get("hit", 0) + x.get("opp", 0), default=None)
        return (best, "all") if best and best.get("n", 0) >= REACT_MIN else (None, None)
    own = ((REACT.get("byStock" + horizon) or {}).get(sid) or {}).get(kind)
    if own and own.get("n", 0) >= REACT_MIN:
        return own, "stock"
    every = (REACT.get("byType" + horizon) or {}).get(kind)
    if every and every.get("n", 0) >= REACT_MIN:
        return every, "all"
    return None, None


def reaction_mult(sid, kind):
    """How much a kind of news should count in a forecast: from how often the price kept moving its way in
    the session after the announcement day, which is the only part a forecast can still catch."""
    st, _ = reaction_for(sid, kind, "C")
    if not st:
        return 1.0
    rate, decided = hit_rate(st, prior=20)
    return max(0.0, min(1.6, 1 + (rate - 0.5) * 2)) if decided else 1.0


def source_mult(source):
    st = (REACT.get("bySource") or {}).get(source or "?")
    if not st:
        return 1.0
    rate, decided = hit_rate(st, prior=30)
    return max(0.6, min(1.3, 1 + (rate - 0.5))) if decided else 1.0


def expectation(e):
    """What this piece of news is likely to do to the price, from the learned record when there is
    one, otherwise from the language model's estimate."""
    kind, d = e.get("rule") or "other", e.get("dir", 0)
    st, scope = reaction_for(e["stockId"], kind)
    st3, _ = reaction_for(e["stockId"], kind, "3")
    if st and d and (st.get("hit", 0) + st.get("opp", 0)):
        decided = st["hit"] + st["opp"]
        out = {"src": "learned", "scope": scope, "n": decided, "hit": round(100 * st["hit"] / decided),
               "avg": round(d * st["sum"] / max(1, st.get("dir", decided)), 2), "absAvg": round(st["abs"] / st["n"], 2)}
        if st3 and st3.get("n"):
            out["avg3"] = round(d * st3["sum"] / max(1, st3.get("dir", st3["n"])), 2)
        return out
    if st:
        return {"src": "learned", "scope": scope, "n": st["n"], "absAvg": round(st["abs"] / st["n"], 2)}
    if e.get("size") is not None:
        return {"src": "model", "size": e["size"], "horizon": e.get("horizon")}
    return None


def reaction_lessons(lessons, now):
    """A lesson whenever a kind of news turns out to move prices much less, or much more, than assumed."""
    for kind, st in (REACT.get("byType") or {}).items():
        decided = st.get("hit", 0) + st.get("opp", 0)
        if decided < 15:
            continue
        hit = st["hit"] / decided                # of the times the price moved, how often it moved the news's way
        band = "weak" if hit < 0.42 else "strong" if hit > 0.62 else "mid"
        bands = REACT.setdefault("bands", {})
        # a kind hovering at the line keeps its band until it is clearly past it: "acquisition" at 62% went
        # strong, mid and strong again within three days, and the same lesson was written twice
        if band == "mid" and ((bands.get(kind) == "strong" and hit >= 0.58) or (bands.get(kind) == "weak" and hit <= 0.46)):
            band = bands[kind]
        if band != bands.get(kind):
            if band != "mid":
                label = TYPE_LABELS.get(kind, kind)
                lessons[:] = [x for x in lessons if not x["id"].startswith(f"l-react-{kind}-")]   # the newer count replaces the older
                add_lesson(lessons, f"l-react-{kind}-{band}-{decided}", now,
                           f"ידיעות מסוג \"{label}\" {'הזיזו את המחיר פחות מהצפוי' if band == 'weak' else 'הזיזו את המחיר בעקביות'}",
                           f"מתוך {decided} ידיעות כאלה שאחריהן המחיר זז (מעבר לתנועת השוק), ב-{round(hit * 100)}% הוא זז בכיוון "
                           f"הצפוי, ובממוצע {signed(st['sum'] / max(1, st.get('dir', decided)), 2, '%')} עד הסגירה הראשונה שאחרי הידיעה.",
                           "ההערכה ליד כל ידיעה כזאת מוצגת לפי התגובות שנמדדו. המשקל בתחזית נקבע בנפרד, לפי מה שקרה ביום "
                           "המסחר שאחרי יום הידיעה, כי רק את זה תחזית עוד יכולה לתפוס.", sig=2, cat="reaction")
            bands[kind] = band


DIGEST_SYSTEM = """You write a short market digest in Hebrew for a private investor's personal stock tracker.
Use only the facts given. A stock carries change_today_pct when its market has traded today, and
change_last_session_pct when it has not opened yet today: then the change is the last session's, never "today's".
session is the day that change belongs to, and at is the hour in Israel at which a headline came out (Tel Aviv closes at 17:25, on Fridays
at 13:50; New York at 23:00). A headline that came after the session closed did not move that price: never tell the two as cause and effect.
before_open_pct and after_close_pct are how far an American stock has moved from that last close in the thin trading
outside regular hours: say so when it matters ("לפני הפתיחה בניו יורק"), and never add it to the session's change.
ex_dividend: in the session the change is of, the stock traded for the first time without a dividend of that size (יום
האקס). Its price dropped by the dividend, which is not a loss, and the change given is already net of it: say so in a few
words, and never call that drop a fall. chance_now: the stock trades right now, and this is the chance that its day ends up or
down from where the price stands: give it in these words when you speak of that stock, and not as a forecast.
"top": 1-2 short sentences on the development that matters most today and what it means for
the price. "lines": one item per stock that moved or had news, most important first, at most 7: the stock's name as
given, and one short plain sentence (what happened, and the bot's forecast where relevant). Natural Hebrew as in an
Israeli financial newspaper, no word-for-word translation, company names as given. No advice to buy or sell, no
emojis, no markdown. Return only JSON: {"top": "...", "lines": [{"stock": "...", "text": "..."}]}"""


def index_move(series, day):
    """An index's change on one session (percent), or None when its latest bar is of another day."""
    return day_change(series) if series and max(series) == day else None


def move_day(mv, today):
    """When the move the owner was told about happened."""
    day = mv.get("bar") or mv["at"][:10]
    return "של היום" if day == today else f"מ-{day[8:10]}.{day[5:7]}"


def day_change(series):
    vals = [v for _, v in sorted((series or {}).items())]
    return round((vals[-1] / vals[-2] - 1) * 100, 2) if len(vals) >= 2 else None


def market_line(bench, future, now):
    """The markets in one line, for the summaries: each index on its latest session, and while New York is closed how
    far the Nasdaq future has moved since."""
    today, parts = now.astimezone(IL).date().isoformat(), []
    for name, sym in (("ת״א-125", BENCH[".TA"]), ("S&P 500", BENCH[""])):
        series = (bench or {}).get(sym) or {}
        if day_change(series) is not None:
            parts.append((max(series) == today, f"{esc(name)} {pct(day_change(series))}"))
    fresh, last = [t for on, t in parts if on], [t for on, t in parts if not on]
    out = ([" · ".join(fresh) + " היום"] if fresh else []) + ([" · ".join(last) + " ביום המסחר האחרון"] if last else [])
    f = future or {}
    if (outside.phase(now) != "day" and f.get("pc") is not None and f.get("after") == outside.last_session(now)
            and now - parse_iso(f["t"]) < timedelta(hours=3)):
        out.append(f"החוזים העתידיים על הנאסד״ק {pct(f['pc'])} מאז הנעילה בניו יורק")
    return ["📊 " + " | ".join(out)] if out else []


def trading_note(now):
    """A line for the summaries on a day the markets do not trade as usual, or none."""
    z = now.astimezone(outside.NY)
    if now.astimezone(IL).weekday() > 4:
        return ["<i>היום אין מסחר: השינויים הם של יום המסחר האחרון, והתחזיות ליום המסחר הבא.</i>"]
    if outside.closed_today(now):
        return ["<i>בניו יורק אין מסחר היום בגלל חג, והתחזיות למניות האמריקאיות הן ליום המסחר הבא.</i>"]
    end = datetime(z.year, z.month, z.day, outside.close_hour(z.date()), tzinfo=outside.NY)
    if end.hour < 16:
        return [f"<i>המסחר בניו יורק {'נסגר היום מוקדם' if now >= end else 'ייסגר היום מוקדם'}, ב-{end.astimezone(IL):%H:%M}, בגלל החג.</i>"]
    return []


def digest(stocks_out, events, now, markets=()):
    """The 9:00 / 13:00 / 17:00 / 22:00 summary: written by the model when it can, plain lines otherwise.
    markets: market_line's."""
    # Everything found since the summary before this one. Until Dec 22 it was always the last five hours by the
    # time of publication, so the 09:00 summary knew nothing of what came between 22:00 and 04:00.
    hour = now.astimezone(IL).hour
    gap = min([(hour - h) % 24 or 24 for h in DIGEST_HOURS])
    hours = max(5, gap)
    since = [e for e in events if (now - parse_iso(e.get("foundAt") or e["at"])) < timedelta(hours=hours)
             and (now - parse_iso(e["at"])) < timedelta(hours=notify.OLD_HOURS)]
    seen_story, news = set(), []
    for e in sorted(since, key=lambda e: (-int(bool(e.get("important"))), -e.get("weight", 1))):
        if e.get("story") in seen_story:
            continue
        seen_story.add(e.get("story"))
        news.append({"stock": e["stockId"], "headline": e.get("titleHe") or e["title"], "why": e.get("summary", "")[:200],
                     "lean": e.get("impact"), "weight": e.get("weight", 1), "at": parse_iso(e["at"]).astimezone(IL).strftime("%Y-%m-%d %H:%M")})
    # A change is "today's" only when the stock's last bar is today's session. The 09:00 digest runs before both
    # markets open and the 13:00 one before New York does: until Dec 22 the last session's change was given to the
    # model, and printed, as today's.
    today = now.astimezone(IL).date().isoformat()
    is_today = lambda s: s.get("barDate", today) == today
    facts = [{"stock": s["name"], "id": s["id"],
              ("change_today_pct" if is_today(s) else "change_last_session_pct"): s.get("changePct"), **({"session": s["barDate"]} if s.get("barDate") else {}),
              **({("before_open_pct" if s["outside"]["k"] == "pre" else "after_close_pct"): s["outside"]["pc"]} if s.get("outside") else {}),
              **({"ex_dividend": f"{money_of(s.get('currency'))(s['exDiv']['a'])}, {s['exDiv']['y']}% of the price".replace(LRM, "")}
                 if (s.get("exDiv") or {}).get("a") else {}),
              **({"chance_now": nowcast.words(s["rest"]["up"])} if s.get("rest") else
                 {"forecast": DIR_HE[s["forecast"]["dir"]] if s.get("forecast") else None, "confidence": (s.get("forecast") or {}).get("confidence")})}
             for s in stocks_out]
    got = ask_model(THESIS_MODELS, DIGEST_SYSTEM, json.dumps({"stocks": facts, "news": news[:15]}, ensure_ascii=False),
                    max_tokens=900) if llm_ready() else None
    head = "\n".join([f"🗞 <b>סיכום מעקב מניות · {now.astimezone(IL):%H:%M}</b>", *markets, *trading_note(now)])
    if got and (got.get("lines") or got.get("top") or got.get("text")):
        parts = [(got, "top", ""), (got, "text", "")] + [(r, "text", "") for r in (got.get("lines") or []) if isinstance(r, dict)]
        if MEND_LIVE:
            safe(mend_texts, [s for s in parts if isinstance(s[0].get(s[1]), str) and hebrew.broken(s[0][s[1]])], now)
        out = [head]
        if got.get("top"):
            out.append(esc(clip(clean_he(got["top"]), 400)))
        rows = [r for r in (got.get("lines") or []) if isinstance(r, dict) and r.get("text")][:7]
        if rows:
            out.append("")
            out += [f"• <b>{esc(r.get('stock', ''))}</b>: {esc(clip(clean_he(r['text']), 240))}" for r in rows]
        elif got.get("text"):
            out.append(esc(clip(clean_he(got["text"]), 2500)))
        return "\n".join(out + held_lines(since, stocks_out) + old_lines(since, stocks_out) + again_line(since, stocks_out))
    out = [head]
    any_today = any(is_today(s) for s in stocks_out if "changePct" in s)
    if not any_today and now.astimezone(IL).weekday() < 5:       # said once, instead of on every line
        out.append("<i>השינויים הם של יום המסחר האחרון: השווקים עוד לא נפתחו היום.</i>")
    when = lambda s: "" if not any_today else " היום" if is_today(s) else " ביום המסחר האחרון"
    meant = lambda s: (s.get("reach") or {}).get("d") or ""         # beside today's move a call says which day it is for
    of_when = lambda s: "" if not any_today or not is_today(s) or not meant(s) else "בבוקר: " if meant(s) == today else "ליום המסחר הבא: "
    top = [n["headline"] for n in news[:3]]
    if top:
        out += ["<b>מה חשוב:</b>"] + [f"• {esc(clip(t, 160))}" for t in top] + [""]
    for s in stocks_out:
        if "forecast" not in s:
            continue
        # While a stock trades, its morning's call is old news: on a rehearsal of Jan 4 2027 a line read "+7.7% today, expected to fall".
        # Then the line tells how the day is likely to end from where the price stands (nowcast.py).
        fc, rest = s["forecast"], s.get("rest")
        icon = ("🟢" if rest["up"] >= 55 else "🔴" if rest["up"] <= 45 else "⚪") if rest else DIR_ICON.get(fc["dir"], "⚪")
        out.append(f"{icon} <b>{esc(s['name'])}</b>"
                   + (f" {pct(s['changePct'])}{when(s)}" if "changePct" in s else "")
                   + (f" (אחרי ניכוי דיבידנד של {money_of(s.get('currency'))(s['exDiv']['a'])})" if (s.get("exDiv") or {}).get("a") else "")
                   + (f" · {'לפני הפתיחה' if s['outside']['k'] == 'pre' else 'אחרי הנעילה'} {pct(s['outside']['pc'])}"
                      if abs((s.get("outside") or {}).get("pc") or 0) >= 1 else "")
                   + (f" · {nowcast.words(rest['up'])}" if rest else f" · {of_when(s)}{DIR_HE[fc['dir']]} ({fc['confidence']}%)")
                   + ("" if rest or fc.get("basis") == "base" else " · לפי סוג הדיווח הרשמי" if fc.get("basis") == "filing"
                      else " · לפי המחיר בניו יורק" if fc.get("basis") == "newyork"
                      else " · לפי המסחר מחוץ לשעות" if fc.get("basis") == "outside" else ""))
    calls = [s["forecast"].get("basis") for s in stocks_out if "forecast" in s and not s.get("rest")]
    trading = any(s.get("rest") and "forecast" in s for s in stocks_out)                    # said once, instead of on every line
    out.append("\n<i>" + (nowcast.NOTE + " " if trading else "")
               + ((("לשאר, התחזית היא" if trading else "התחזיות הן") + " לפי ההרגל של כל מניה ב-60 ימי המסחר האחרונים" + (", חוץ מאלה שכתוב לידן אחרת" if any(b != "base" for b in calls) else "") + ". ") if "base" in calls else "")
               + f"{len(since)} כותרות חדשות ב-{hours} השעות האחרונות.</i>")
    return "\n".join(out + held_lines(since, stocks_out) + old_lines(since, stocks_out) + again_line(since, stocks_out))


def reach_block(stocks_out, forecasts, now, events=()):
    """For the 09:00 summary: between which prices the owner's main stocks are expected to close today, and how many closes of the last
    judged day fell inside theirs. "" when none of them trades today. After a turn of the war since their last close it is said that
    the ranges were not measured on such days."""
    today, rows, closed = now.astimezone(IL).date().isoformat(), [], []
    for s in stocks_out:
        r, money = s.get("reach") or {}, money_of(s.get("currency"))
        if s.get("focus") and not s.get("muted") and r.get("d") == today:
            note = {"results": ", היא מגיבה לדוחות", "weekend": ", אחרי סוף שבוע"}.get(r.get("why"), "")
            rows.append(f"• {esc(s['name'])}: בין {money(r['pLo'])} ל-{money(r['pHi'])} ({pct(r['lo'])} עד {pct(r['hi'])}{note})")
            if s.get("barDate"):
                suffix = ".TA" if s.get("currency") == "ILS" else ""
                closed.append(_close_time(datetime.fromisoformat(s["barDate"]).replace(tzinfo=MARKET_CLOSE[suffix][0]), suffix))
    if not rows:
        return ""
    turned = safe(war.turn, events, min(closed), parse_iso) if closed else None
    if turned:
        rows.append(f"⚠️ מאז הסגירה האחרונה: {esc((turned.get('titleHe') or turned['title']).rstrip(' .'))}. הטווחים נמדדו על כל הימים יחד ולא על ימים שאחרי אירוע כזה, והמניות עלולות לצאת מהם.")
    done = ranges.graded(forecasts)
    last = max((f.get("targetDate") or "" for f in done), default="")
    mine = [f for f in done if f.get("targetDate") == last]
    said = f"ב-{int(last[8:10])}.{int(last[5:7])} נפלו בתוך הטווח {sum(f['in'] for f in mine)} מתוך {len(mine)} סגירות. " if last else ""
    return "\n".join(["📐 <b>היכן צפויה הסגירה היום</b>", *rows, f"<i>בערך {ranges.model.RANGE_IN} מכל 100 סגירות נופלות בתוך טווח כזה. {said}הטווח של שאר המניות מופיע באתר.</i>"])


def war_record(rec, stocks_out, events, now, load=None):
    """The last war that began after a close of Tel Aviv, kept from scan to scan: {"at", "title", "opens": the day Tel Aviv trades next, "until":
    when that day closes, "months" and "lasted": the rounds before it, "rows": [[name, war.then]]: what its stocks and the owner's main ones did in
    them}. Until then no forecast and no range here knows of it. A new one is opened by the reader's 5 for a fact about a war (war.turn), and not
    within war.APART of the last: the same war is told of again and again."""
    ta = [s for s in stocks_out if s.get("currency") == "ILS" and s.get("barDate")]
    if not ta:
        return rec
    if rec and now - parse_iso(rec["at"]) < war.APART:
        again = war_past(rec["at"], stocks_out, load) if now < parse_iso(rec["until"]) and war_rounds(rec["at"]) != {k: rec.get(k) for k in ("months", "lasted")} else None
        # only the rounds and their numbers: a record that is opened anew would take a later headline, and tell it all again. And nobody may be lost
        return dict(rec, **again) if again and {name for name, _ in rec["rows"]} <= {name for name, _ in again["rows"]} else rec
    closed = max(_close_time(datetime.fromisoformat(s["barDate"]).replace(tzinfo=IL), ".TA") for s in ta)
    e = war.turn(events, min(closed, now), parse_iso, began=True)
    opens = min((s["reach"]["d"] for s in ta if (s.get("reach") or {}).get("d")), default="")
    if not e or not opens:
        return rec
    return {"at": e["at"], "title": (e.get("titleHe") or e["title"]).rstrip(" ."), "opens": opens,
            "until": iso(_close_time(datetime.fromisoformat(opens).replace(tzinfo=IL), ".TA")), **war_past(e["at"], stocks_out, load)}


def war_rounds(at):
    """The rounds before a war that began at a moment, as its record keeps them."""
    rounds = war.earlier(parse_iso(at))
    return {"months": [month for _, month, _ in rounds], "lasted": [lasted for *_, lasted in rounds]}


def war_past(at, stocks_out, load=None):
    """Them, with what each stock did: the index of Tel Aviv, its stocks and the owner's main ones, those that were traded in every round."""
    bars, rounds = ((load or research.load)(research.BARS, {}) or {}).get("t") or {}, war.earlier(parse_iso(at))
    rows = [["ת״א-125", "^TA125.TA"]]
    for s in stocks_out:
        ta = s.get("currency") == "ILS"
        if s.get("barDate") and not s.get("muted") and (ta or s.get("focus")):
            rows.append([s["name"], f"{s.get('ticker')}{'.TA' if ta else ''}"])          # Elbit is there twice: by its price in New York too
    done = lambda ticker: war.then(bars.get(ticker) or {}, rounds, lambda d: _close_time(datetime.fromisoformat(d), ".TA" if ticker.endswith(".TA") else ""))
    return dict(war_rounds(at), rows=[[name, got] for name, got in ((name, done(ticker)) for name, ticker in rows) if got and all(got)])


def war_behind(rec, st, now):
    """What a sharp move with no reason of its own is set against while the last war that began is not in the prices yet: on Monday Jan 4 2027
    El Al would have fallen 5 percent and the alert said that no reason was found. Every stock of Tel Aviv, and the defence stocks of New York."""
    near = (st.get("ticker") or "").endswith(".TA") or st.get("category") == "defense"
    return rec["title"] if rec and near and now < parse_iso(rec["until"]) else ""


def war_facts(rec, st, out, now):
    """What a stock's analysis is told of a war that began after its last close, or None. Without it the analysis of Jan 2 2027 would have had the
    day's headlines with "-1" beside them for a bank, and nothing to say that the price was from before. What the share did in the rounds before is
    not told: of the four analyses of that morning that gave it, one left a figure out and one called a rise from 6.5 to 9.5 percent a slowdown. The
    page and the summary take it from the prices (war_past). A company that is not traded is told of the war too: that morning's analysis of Israel
    Aerospace had "record demand" because of it, which no headline told."""
    title = war_behind(rec, st, now)
    if not title:
        return None
    suffix = ".TA" if (st.get("ticker") or "").endswith(".TA") else ""
    if out.get("barDate"):
        if _close_time(datetime.fromisoformat(out["barDate"]), suffix) > parse_iso(rec["at"]):
            return None
    elif st.get("ticker"):
        return None
    return {"headline": title, "reported": parse_iso(rec["at"]).astimezone(IL).strftime("%Y-%m-%d %H:%M")}


def war_block(began, now):
    """What the stocks did in the rounds before, for the 09:00 summary: on the first morning after a war began, and on the morning Tel Aviv opens."""
    if not began or not (began["opens"] == now.astimezone(IL).date().isoformat() or now - parse_iso(began["at"]) < timedelta(hours=24)):
        return ""
    months = began["months"]
    return war.precedents(list(zip(months, began.get("lasted") or [""] * len(months))), [(esc(name), got) for name, got in began["rows"]], pct)


def ending_block(stocks_out, told=False):
    """For the summaries while a market is open: where the owner's main stocks are likely to end the day from where they stand. told: the
    chances stand in the summary's own lines, and only the two prices are left to tell."""
    rows = []
    for s in stocks_out:
        if s.get("rest") and s.get("focus") and not s.get("muted"):
            money = money_of(s.get("currency"))
            rows.append((esc(s["name"]), s["changePct"], s["rest"], (money(s["rest"]["pLo"]), money(s["rest"]["pHi"])) if "pLo" in s["rest"] else None))
    return nowcast.between(rows) if told else nowcast.message(rows, pct)


def held_lines(since, stocks_out):
    """The headlines the second look kept from ringing, by name: should it ever hold back something that mattered,
    the owner sees it in the next summary."""
    names, stories, out = dict({s["id"]: s["name"] for s in stocks_out}, macro="מאקרו"), set(), []
    for e in sorted((e for e in since if e.get("look")), key=lambda e: (-e.get("weight", 1), -e.get("quality", 0))):
        if (e["stockId"], e.get("story")) in stories:
            continue
        stories.add((e["stockId"], e.get("story")))
        out.append(f"• {esc(names.get(e['stockId'], e['stockId']))}: {esc(clip(e.get('titleHe') or e['title'], 110))}")
    more = [f"• ועוד {len(out) - 5}, באתר"] if len(out) > 5 else []
    return ["", "🔕 <b>נמצאו ולא נשלחו כהתראה</b>, כי הן חוזרות על מה שכבר נשלח:", *out[:5], *more] if out else []


def old_day(past):
    return {"?": "(כתבה ישנה שקיבלה תאריך חדש)", "!": "(סימנת אותה כשגויה)"}.get(past) or f"(מ-{int(past[8:10])}.{int(past[5:7])} או קודם)"


def old_lines(since, stocks_out):
    """The old stories that came round again and would have rung, by name and with the day they are from: should one of
    them be news after all, the owner sees it in the next summary."""
    names, seen, out = dict({s["id"]: s["name"] for s in stocks_out}, macro="מאקרו"), set(), []
    for e in sorted((e for e in since if e.get("past") and e["past"] != "!" and (e.get("was") or {}).get("important")), key=lambda e: -(e["was"].get("weight") or 1)):
        if (e["stockId"], e["past"]) in seen:
            continue
        seen.add((e["stockId"], e["past"]))
        out.append(f"• {esc(names.get(e['stockId'], e['stockId']))}: {esc(clip(e.get('titleHe') or e['title'], 110))} {old_day(e['past'])}")
    return ["", "🕰 <b>ידיעות ישנות שחזרו לכותרות</b>, ולכן בלי התראה:", *out[:4]] if out else []


def again_line(since, stocks_out):
    """The important headlines that got no alert because they repeat one already sent: counted, not hidden."""
    names = dict({s["id"]: s["name"] for s in stocks_out}, macro="מאקרו")
    n = {}
    for story in {(e["stockId"], e.get("story") or e["id"]) for e in since if e.get("noAlert") == "again" and not e.get("look")}:
        n[story[0]] = n.get(story[0], 0) + 1
    if not n:
        return []
    by = ", ".join(f"{esc(names.get(k, k))} ({v})" for k, v in sorted(n.items(), key=lambda kv: -kv[1]))
    return [f"\n<i>🔁 ידיעות שחזרו על מה שכבר נשלח, ולכן בלי התראה נפרדת: {by}. כולן באתר.</i>"]


POSTMORTEM_SYSTEM = """You review a missed stock forecast for a private investor's tracker, in Hebrew.
You get the forecast, the reasons behind it, the actual price move and the headlines around that time.
Explain plainly why the price moved, what the forecast missed or misread, and one rule that would have helped.
Use only the facts given; if they do not explain the move, say so. No advice to buy or sell.
Return only JSON: {"cause": "<1-2 sentences>", "missed": "<1 sentence>", "lesson": "<1 sentence rule>",
"significance": <1 small, 2 meaningful, 3 major>, "adjust": {"signal": "<one of the signal kinds given, or empty>",
"change": "<down | up | empty>"}}"""


def post_mortems(forecasts, events, stocks_by_id, lessons, now, budget=2):
    """Every confident next-day call that missed by a real move is examined: by the model when it can,
    otherwise from the record. The signal that misled is weighted down for that stock, and a lesson says why."""
    done = 0
    for f in forecasts:
        if f.get("resolvedAt") != iso(now) or f.get("outcome") != "wrong" or f["dir"] == "flat":
            continue
        if (int(f.get("horizonDays") or 1) != 1 or (f.get("confidence") or 0) < 58 or not f.get("priceAt")
                or f.get("basis") in RULE_BASES):
            continue
        chg = (f["priceAfter"] / f["priceAt"] - 1) * 100
        if abs(chg) < 2:
            continue
        st = stocks_by_id.get(f["stockId"]) or {"name": f["stockId"]}
        made = parse_iso(f["at"])
        around = [e for e in events if e["stockId"] in (f["stockId"], "macro")
                  and made - timedelta(days=2) <= parse_iso(e["at"]) <= now][:14]
        kinds = sorted({e.get("rule") or "other" for e in around} | {f.get("signal") or "other"})
        got = None
        if done < budget and llm_ready():
            got = ask_model(THESIS_MODELS, POSTMORTEM_SYSTEM, json.dumps({
                "company": st.get("nameEn") or st["name"], "forecast": DIR_HE.get(f["dir"]), "confidence": f.get("confidence"),
                "deciding_signal": f.get("signal"), "actual_move_pct": round(chg, 2), "signal_kinds": kinds,
                "headlines": [{"at": e["at"][:16], "headline": e.get("titleHe") or e["title"], "lean": e.get("impact"),
                               "kind": e.get("rule"), "weight": e.get("weight")} for e in around]}, ensure_ascii=False),
                max_tokens=700)
            done += 1
        adj = (got or {}).get("adjust") or {}
        kind = adj.get("signal") if adj.get("signal") in kinds else (f.get("signal") or "other")
        up = adj.get("change") == "up"
        cur = (ADJ.get(f["stockId"]) or {}).get(kind, 1.0)
        vkey = f"{f['stockId']}|{kind}"
        ADJ_VOTES[vkey] = ADJ_VOTES.get(vkey, 0) + (1 if up else -1)
        new = cur
        if abs(ADJ_VOTES[vkey]) >= ADJ_MIN_CASES:    # one miss is noise; several the same way are a reason
            new = round(max(0.5, min(1.5, cur * (1.15 if ADJ_VOTES[vkey] > 0 else 0.85))), 2)
            ADJ.setdefault(f["stockId"], {})[kind] = new
            ADJ_VOTES[vkey] = 0
        label = TYPE_LABELS.get(kind, "מומנטום" if kind == "momentum" else kind)
        try:
            sig = max(1, min(3, int((got or {}).get("significance") or (3 if abs(chg) >= 5 else 2))))
        except (TypeError, ValueError):
            sig = 2
        if got and got.get("cause"):
            what = f"{got['cause']} {got.get('missed', '')}".strip()
            fix = (f"{got.get('lesson', '')} " + (f"המשקל של \"{label}\" {b_(st['name'])} עודכן לפי {new:.2f}." if new != cur else
                   f"המשקל של \"{label}\" {b_(st['name'])} ישתנה רק אחרי {ADJ_MIN_CASES} מקרים דומים; החטאה אחת אינה ראיה.")).strip()
        else:
            tops = "; ".join((e.get("titleHe") or e["title"])[:80] for e in around[:2])
            what = f"האות שהכריע את התחזית היה \"{label}\"." + (f" ידיעות באותו זמן: {tops}." if tops else "")
            fix = (f"המשקל של \"{label}\" {b_(st['name'])} ירד לפי {new:.2f}, עד שהרקורד ישתפר." if new != cur else
                   f"המשקל של \"{label}\" {b_(st['name'])} ישתנה רק אחרי {ADJ_MIN_CASES} מקרים דומים; החטאה אחת אינה ראיה.")
        add_lesson(lessons, f"l-miss-{f['id']}", now,
                   f"החטאה {b_(st['name'])}: צפינו ש{DIR_HE.get(f['dir'], '')} ({f.get('confidence')}%), המניה זזה {pct(chg)}",
                   what, fix, f["stockId"], sig=sig, cat="miss")


def time_to_find(events, now, days=7):
    """How soon after its publication a story that matters is here: {"min": the median in minutes, "hour": percent within the hour, "n": stories}, over the
    stories on the companies of a week (weight 3 and up, each by its first report, no old one), or None for too few. Until Jan 2 2027 the figure shown was
    the median of the last 300 headlines of any kind, late copies and the backlog of new papers among them: "9.5 hours", when it was 18 minutes."""
    by = {}
    for e in events:
        if e["stockId"] != "macro" and e.get("foundAt") and e.get("via") not in (None, "", "backfill") and now - parse_iso(e["foundAt"]) <= timedelta(days=days):
            by.setdefault((e["stockId"], e.get("story") or e["id"]), []).append(e)
    took = sorted((parse_iso(min(x["foundAt"] for x in v)) - parse_iso(min(x["at"] for x in v))).total_seconds() / 60
                  for v in by.values() if max(x.get("weight", 1) for x in v) >= 3 and not any(x.get("past") for x in v))
    took = [m for m in took if 0 <= m <= 72 * 60]
    return {"min": round(took[len(took) // 2]), "hour": round(100 * sum(m <= 60 for m in took) / len(took)), "n": len(took)} if len(took) >= 20 else None


def search_summary(state, ai_terms, learned, now, events=()):
    """For the site: what each engine found in the last week, how soon stories are found, extra phrases."""
    eng = {}
    for day, row in (state.get("engines") or {}).items():
        for k, v in row.items():
            e = eng.setdefault(k, {"items": 0, "new": 0})
            e["items"] += v.get("items", 0)
            e["new"] += v.get("new", 0)
    eng = {k: v for k, v in eng.items() if v["items"]}       # a source that returned nothing all week (or was removed)
    return {"engines": eng, "found": time_to_find(events, now),
            "aiQueries": sum(len((v or {}).get("queries", [])) for v in ai_terms.values()),
            "aiAliases": sum(len((v or {}).get("aliases", [])) for v in ai_terms.values()),
            "promoted": sum(len(v) for v in learned.values())}


def weekly_report(stocks_out, forecasts, events, lessons, hist_by_id, now):
    """Saturday evening: what happened this week and what the bot learned from it."""
    week = now - timedelta(days=7)
    lines = ["📆 <b>סיכום שבועי של מעקב המניות</b>"]
    for h, name in ((1, "ליום"), (5, "לשבוע")):
        done = [f for f in forecasts if int(f.get("horizonDays") or 1) == h and f.get("resolvedAt")
                and parse_iso(f["resolvedAt"]) >= week and f["dir"] != "flat"]
        if done:
            ok = sum(f["outcome"] == "correct" for f in done)
            lines.append(f"תחזיות כיוון {name}: {ok} מתוך {len(done)} פגעו ({round(100 * ok / len(done))}%).")
    moves = []
    for o in stocks_out:
        closes = (hist_by_id.get(o["id"]) or (None, []))[1]
        if len(closes) >= 6:
            moves.append(((closes[-1][1] / closes[-6][1] - 1) * 100, o["name"]))
    if moves:
        moves.sort()
        up, down = [x for x in moves[::-1] if x[0] > 0][:3], [x for x in moves if x[0] < 0][:3]
        if up:
            lines.append("🟢 עלו הכי הרבה: " + ", ".join(f"{esc(n)} {pct(m)}" for m, n in up))
        if down:     # only stocks that did fall: in a strong week the list named one that rose 1.1%
            lines.append("🔴 ירדו הכי הרבה: " + ", ".join(f"{esc(n)} {pct(m)}" for m, n in down))
    imp = [e for e in events if e.get("important") and parse_iso(e["at"]) >= week]
    lines.append(f"עדכונים חשובים השבוע: {len(imp)}.")
    good = [(st["hit"] / (st["hit"] + st["opp"]), k, st["hit"] + st["opp"]) for k, st in (REACT.get("byType") or {}).items()
            if st.get("hit", 0) + st.get("opp", 0) >= REACT_MIN]
    if good:
        good.sort()
        best, worst = good[-1], good[0]
        lines.append(f"סוג הידיעות שהכי עבד: {TYPE_LABELS.get(best[1], best[1])} ({round(best[0] * 100)}% בכיוון, {best[2]} ידיעות).")
        if worst[1] != best[1]:
            lines.append(f"הכי פחות: {TYPE_LABELS.get(worst[1], worst[1])} ({round(worst[0] * 100)}%).")
    new = [x for x in lessons if x.get("at") and parse_iso(x["at"]) >= week]
    if new:
        lines.append("<b>לקחים חדשים:</b>")
        lines += [f"• {esc(x['title'])}" for x in new[:4]]
    return "\n".join(lines)


CALIB = {}       # measured hit rate of directional calls by signal strength, set at the start of each run
SCORE_BINS = (3, 6, 10)


def score_bin(score):
    a = abs(score)
    return sum(a >= b for b in SCORE_BINS)


def calibration(forecasts):
    """How often next-day calls of each signal strength were right. Used as the confidence itself
    once a strength band has enough judged calls, so 60% means "right about 6 times in 10"."""
    bins = {}
    for f in forecasts:
        if (f.get("outcome") and f["dir"] != "flat" and int(f.get("horizonDays") or 1) == 1 and "score" in f
                and f.get("basis") not in RULE_BASES):
            b = bins.setdefault(score_bin(f["score"]), [0, 0])
            b[0] += 1
            b[1] += f["outcome"] == "correct"
    return {k: {"n": n, "hit": round(h / n, 3)} for k, (n, h) in bins.items()}


BASE_DAYS = 60            # sessions a stock's own usual behaviour is read from
BASE_MARGIN = 0.05        # a direction must be this much more common than "stays in range" to be called
FAST_DECAY = 0.85          # how fast the recent-swing part of the habit forgets a day (about a week)
FAST_SHARE = 0.5           # its share of the habit call; tested from 0.3 to 0.7, all better than none
BASE_MIN = 40             # sessions the habit is read from the stock's own days alone
YOUNG_MIN = 10            # a new listing: from this many sessions, its days blended with its daily swing


def base_rates(closes):
    """How this stock's days usually end, by the same bands the forecasts are judged with: the share of the
    last sessions that rose more than 0.5%, fell more than 0.5%, or stayed within 1.5% either way."""
    tail = closes[-(BASE_DAYS + 1):]
    chg = [(b[1] / a[1] - 1) * 100 for a, b in zip(tail, tail[1:]) if a[1]]
    n = len(chg)
    if n < YOUNG_MIN:
        return None
    up, down, flat = (sum(c > 0.5 for c in chg) / n, sum(c < -0.5 for c in chg) / n,
                      sum(abs(c) <= 1.5 for c in chg) / n)
    if n >= BASE_MIN:
        out = {"n": n, "up": up, "down": down, "flat": flat}
        # The fast part: the last few sessions' swing, weighted so that a day counts less each day after it
        # (a news shock shows up in it the next morning, not weeks later). Half the call comes from it, half
        # from the 60-session counts. Tested on five years of bars (Mar 2023 to Dec 2026, about 31,700 calls):
        # right 59.4% of the time against 58.9% for the counts alone, better in every year, and on the
        # watched stocks 49.6% against 48.5%.
        usual = math.sqrt(sum(c * c for c in chg) / n)
        var = usual * usual
        for c in chg:
            var = FAST_DECAY * var + (1 - FAST_DECAY) * c * c
        now_swing = max(math.sqrt(var), 0.25)
        move, still = 1 - _phi(0.5 / now_swing), 2 * _phi(1.5 / now_swing) - 1
        mix = lambda own, model: (1 - FAST_SHARE) * own + FAST_SHARE * model
        out["fast"] = {"up": mix(up, move), "down": mix(down, move), "flat": mix(flat, still),
                       "swing": round(now_swing, 1), "usual": round(usual, 1)}
        return out
    # A newly listed stock (Anthropic in its first weeks): its few sessions are blended with what a stock of
    # its daily swing usually does, the missing sessions taking the swing's share. Tested on five years of bars:
    # read from only 10-20 sessions this way, the call is right as often as the full 60-session habit, while
    # the few sessions alone are about a point worse.
    swing = max(math.sqrt(sum(c * c for c in chg) / n), 0.25)
    move = 1 - _phi(0.5 / swing)                   # either way, more than 0.5%
    still = 2 * _phi(1.5 / swing) - 1              # within 1.5%
    w = BASE_MIN - n
    blend = lambda own, model: (own * n + model * w) / BASE_MIN
    return {"n": n, "up": blend(up, move), "down": blend(down, move), "flat": blend(flat, still),
            "young": True, "swing": round(swing, 1)}


# How often a habit call has actually been right, by the rate it was called at (5-point bins). Measured on
# five years of daily prices of the watched stocks and their peers (Mar 2023 to Dec 2026, about 31,700 calls),
# each read from the 60 sessions before it, half counts and half recent swing as in base_rates. "No
# direction" is right about as often as the rate says. "Up" or "down" is not: a stock that rose on most
# recent days keeps moving, but as often against its streak as with it, so a stronger streak is no surer.
HABIT_HIT = {
    "move": {40: 43, 45: 47, 50: 43},
    "flat": {35: 40, 40: 46, 45: 51, 50: 55, 55: 60, 60: 64, 65: 67, 70: 70, 75: 76, 80: 82, 85: 84, 90: 88, 95: 88},
}
# The same call five sessions later, by the weekly bands (1%, and 3.35% either way). A quiet stock leaves its weekly
# band more often than its daily one: "no direction" is right 3 to 5 points less.
WEEK_HIT = {
    "move": {40: 45, 45: 46, 50: 46},
    "flat": {35: 37, 40: 43, 45: 49, 50: 52, 55: 57, 60: 61, 65: 65, 70: 66, 75: 71, 80: 78, 85: 84, 90: 83, 95: 83},
}
RATES = {}                # both tables as measured again last night (model.rate_study), set at the start of each run
RATE_DRIFT = 12           # further than this from the fixed table is a fault in the prices, not news about the market


def call_rates(base):
    """The rates a habit call is made from: the fast blend when there is one, the counts otherwise."""
    return (base or {}).get("fast") or base


def habit_confidence(kind, rate, h=1):
    """The confidence a habit call has earned: its measured hit rate at this habit rate, h sessions ahead."""
    table = (HABIT_HIT if h == 1 else WEEK_HIT)[kind]
    b = min(max(int(100 * rate + 1e-9) // 5 * 5, min(table)), max(table))
    got = ((RATES.get(str(h)) or {}).get(kind) or {}).get(str(b))
    return max(35, got if isinstance(got, (int, float)) and abs(got - table[b]) <= RATE_DRIFT else table[b])


def week_confidence(direction, basis, conf, rate=None):
    """What the same call has been worth five sessions ahead. rate: the habit rate it was made at, if it was the habit's."""
    if direction == "flat":
        return habit_confidence("flat", rate, 5) if rate is not None else min(conf, habit_confidence("flat", conf / 100, 5))
    # Up or down: never surer than for a day. The table says a point or two more, but "down" alone came true less often
    # than that (42-43% over the years, 46% lately), and telling the two apart came no closer to what happened. News,
    # results, filings and a price outside this market's hours have not been measured this far: they get no more.
    return min(conf, habit_confidence("move", rate if rate is not None else 0.45, 5))


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _habit_words(base):
    """How the habit was read, for the reason text: a young listing's rates are partly its swing, not counts."""
    if base.get("young"):
        return (f"המניה נסחרת רק {base['n']} ימי מסחר, ולכן ההערכה משלבת את הימים האלה עם התנודה היומית "
                f"הרגילה שלה (כ-{base['swing']}% ביום): ")
    return f"ב-{base['n']} ימי המסחר האחרונים "


NEWS_PRIOR = 30           # how many imaginary calls the starting belief about news calls is worth
NEWS_P0 = 0.45            # that belief: a direction named for a stock is right about this often (years of bars)


def news_dir(f):
    """The direction the news score named in this recorded call, whether or not it became the official call."""
    if "newsDir" in f:
        return f["newsDir"]
    return f["dir"] if f.get("basis", "news") not in RULE_BASES and f["dir"] != "flat" else None


def news_ok(f):
    return f["newsOk"] if "newsOk" in f else f.get("outcome") == "correct"


def news_record(forecasts):
    """(right, judged) over the next-day calls in which the news score named a direction."""
    done = [f for f in forecasts if f.get("outcome") and int(f.get("horizonDays") or 1) == 1 and news_dir(f)]
    return sum(bool(news_ok(f)) for f in done), len(done)


def news_trust(forecasts):
    """How often a direction named by the news should be expected to be right: the bot's own record, pulled
    toward the long-run rate until there are enough judged calls to speak for themselves."""
    k, n = news_record(forecasts)
    return (NEWS_PRIOR * NEWS_P0 + k) / (NEWS_PRIOR + n)


def fast_words(base, direction):
    """One sentence when the recent swing changed the habit call: the counts alone would have said otherwise."""
    fast = base["fast"]
    lean = max(("up", "down"), key=lambda d: base[d])
    by_counts = lean if base[lean] >= base["flat"] + BASE_MARGIN else "flat"
    if by_counts == direction:
        return ""
    more = fast["swing"] > fast["usual"]
    return (f" בימים האחרונים המניה זזה בכ-{fast['swing']}% ביום, {'יותר' if more else 'פחות'} מהרגיל שלה "
            f"(כ-{fast['usual']}%), ולכן ההערכה {'מצפה לתזוזה' if direction != 'flat' else 'נוטה להישארות בטווח'}.")


NEWS_PROVE_N = 30         # judged news calls needed before the news may make the official call
STRONG_CONF = 60          # a habit call this sure is a "strong call": on five years of the watched stocks, right 63%


def news_proven(k, n, earned):
    """Whether calls named by the news have earned the right to replace the habit: on their own record alone,
    with no starting belief, even the low end of a fair range (one-sided 90%) must beat the habit's measured
    hit. Until Dec 17 the news won whenever a hopeful starting belief (45%) said so, and on the bot's own
    record those calls were right 2 times in 9 where the habit would have been right 5 times."""
    if n < NEWS_PROVE_N:
        return False
    p, z = k / n, 1.2816
    low = (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)
    return low > earned / 100


def make_forecast(score, reasons, accuracy, now, cap=None, earnings_in=None, base=None, trust=None, record=None,
                  event=None, filing=None, newyork=None, early=None):
    thr = PARAMS["threshold"]
    direction = "up" if score > thr else "down" if score < -thr else "flat"
    said = direction if direction != "flat" else None          # what the news score says, kept for grading
    basis, base_text = "news", ""
    if said and trust is not None and base:
        # The news has to earn the call. If the stock's own habit is right more often than news calls have
        # been, the habit makes the official call and the news call is only graded in the background.
        # the call the habit would make, and how often such a call has been right
        rt = call_rates(base)
        move = max(("up", "down"), key=lambda d: rt[d])
        lean, earned = ((move, habit_confidence("move", rt[move])) if rt[move] >= rt["flat"] + BASE_MARGIN
                        else ("flat", habit_confidence("flat", rt["flat"])))
        k, n = record or (0, 0)
        if not news_proven(k, n, earned):
            if lean != said:
                reasons = list(reasons) + [f"החדשות מצביעות על {'עלייה' if said == 'up' else 'ירידה'}, אבל תחזיות לפי "
                                           f"חדשות פגעו עד עכשיו ב-{k} מתוך {n}, לא יותר מההרגל של המניה. הן ממשיכות "
                                           f"להיבדק ברקע"]
            direction = "flat"                                  # falls through to the habit call below
    # a smooth curve: strong signals approach 70%, never past it, until the record says otherwise
    conf = 40 + 30 * (1 - math.exp(-abs(score) / 5)) if direction != "flat" else 40
    if direction == "flat" and base:
        # no news signal: say what this stock most often does, at the rate it actually does it. For a stock
        # whose ordinary day is bigger than the "no direction" band, "no direction" is the least likely call.
        rt = call_rates(base)
        lean = max(("up", "down"), key=lambda d: rt[d])
        if rt[lean] >= rt["flat"] + BASE_MARGIN:
            direction, basis, conf = lean, "base", habit_confidence("move", rt[lean])
            if base.get("young"):
                base_text = (f"אין אות חדשותי חזק. לפי ההתנהגות הרגילה של המניה: {_habit_words(base)}"
                             f"{'עלייה' if lean == 'up' else 'ירידה'} של יותר מחצי אחוז צפויה בכ-{round(100 * base[lean])}% "
                             f"מהימים, והישארות בטווח של אחוז וחצי רק בכ-{round(100 * base['flat'])}%.")
            else:
                base_text = (f"אין אות חדשותי חזק. לפי ההתנהגות הרגילה של המניה: {_habit_words(base)}היא "
                             f"{'עלתה' if lean == 'up' else 'ירדה'} ביותר מחצי אחוז ב-{round(100 * base[lean])}% מהימים, "
                             f"ונשארה בטווח של אחוז וחצי רק ב-{round(100 * base['flat'])}%.")
        else:
            basis, conf = "base", habit_confidence("flat", rt["flat"])
            if base.get("young"):
                base_text = (f"{_habit_words(base)}הישארות בטווח של אחוז וחצי צפויה בכ-{round(100 * base['flat'])}% "
                             f"מהימים.")
            else:
                base_text = (f"{_habit_words(base)}המניה נשארה בטווח של אחוז וחצי ב-{round(100 * base['flat'])}% "
                             f"מהימים.")
    if basis == "base" and base_text and base.get("fast"):
        base_text += fast_words(base, direction)
    if filing and basis != "news" and not event:
        # A fresh filing of a kind that has beaten the habit on years of filings makes the call for the session
        # that reacts to it, at the rate it was right then.
        direction, basis = filing["lean"], "filing"
        conf = max(40, min(65, filing["leanHit"]))
        base_text = (f"היום המניה מגיבה ל{FILING_WORDS.get(filing['kind'], 'דיווח רשמי')}. ב-{filing['judged']} ימים כאלה "
                     f"במניות האמריקאיות שברשימה היא {'עלתה' if direction == 'up' else 'ירדה'} ביותר מחצי אחוז ב-"
                     f"{round(filing['leanHit'])}% מהמקרים, מול {round(filing['habitHit'])}% פגיעה של ההרגל באותם ימים.")
    if event and direction == "flat":
        # The session that reacts to results almost never stays in range (measured on years of filings), so
        # "no direction" is the one call that is nearly sure to be wrong. Which way is a coin flip: say so.
        direction = max(("up", "down"), key=lambda d: call_rates(base)[d]) if base else "up"
        basis, conf = "base", 50
        base_text = (f"היום המניה מגיבה לדוחות. ב-{event['n']} ימים כאלה במניות האמריקאיות שברשימה היא נשארה בטווח של "
                     f"אחוז וחצי רק ב-{event['flat']}% מהם (ביום רגיל בערך פי שבעה), ולכן \"ללא כיוון\" אינה תחזית סבירה. "
                     f"הכיוון עצמו היה הטלת מטבע: עלייה ב-{event['up']}% מהמקרים.")
    if newyork:
        # The stock's own price in New York, hours after Tel Aviv closed: it already holds whatever the news did
        # Its stated odds are not told apart above the rate it has really been right: 29 calls stated at 70% and
        # more came true on 66%. So it never sounds surer than its record.
        direction, basis = newyork["call"], "newyork"
        conf = max(40, min(newyork["rate"], round(newyork.get("usedHit") or 60)))
        base_text, reasons = newyork_words(newyork, direction), []
    elif early:
        # What the stock and the index futures did in New York since the last close, before the coming session opens
        direction, basis, conf = early["call"], "outside", max(40, min(85, early["rate"]))
        base_text, reasons = early_words(early), []
    measured = CALIB.get(score_bin(score))
    if direction != "flat" and basis == "news" and trust is not None:
        # confidence is what the record supports, nudged a little by how strong the signal is
        conf = max(30, min(75, 100 * trust + 4 * (1 - math.exp(-abs(score) / 5))))
    elif direction != "flat" and basis == "news" and measured and measured["n"] >= 12:
        conf = max(35, min(80, 100 * measured["hit"]))
    if earnings_in is not None and 0 <= earnings_in <= 2:
        conf = min(conf, 50)   # results can move the price either way, whatever the news said before
        reasons = list(reasons) + ["דוחות " + ("היום" if earnings_in == 0 else "מחר" if earnings_in == 1 else "בעוד יומיים")
                                   + ": אי ודאות גבוהה"]
    if direction != "flat" and basis == "news" and trust is None:   # older caps, used only without a measured trust
        if accuracy is not None and accuracy < 0.5:
            conf = min(conf, 45)   # the track record is poor, so do not sound sure
        if cap:
            conf = min(conf, cap)  # high-confidence calls have not been earning their confidence
        if not llm_ready():
            conf = min(conf, 55)   # headlines were sorted by keywords only, so do not sound sure
    text = "אותות: " + ", ".join(reasons) + "." if reasons else "" if base_text else "אין אותות מספיק חזקים לכיוון כלשהו."
    text = (text + " " + base_text).strip()
    out = {"dir": direction, "confidence": round(conf), "reason": text, "at": iso(now), "score": round(score, 2),
           "basis": basis, "newsDir": said}
    week = week_confidence(direction, basis, conf, call_rates(base)[direction] if basis == "base" and base and not event else None)
    if earnings_in is not None and 0 <= earnings_in <= 7:
        week = min(week, 50)       # results inside the week: a cap by judgement, not a measured rate
    out["week"] = round(week)
    if basis == "base" and round(conf) >= STRONG_CONF:
        out["strong"] = True
    return out


def newyork_words(ny, direction):
    """Why the New York price makes the call, for the forecast's explanation."""
    side = "מעל" if ny["gap"] > 0 else "מתחת ל"
    text = (f"בניו יורק המניה נסחרה לאחרונה ({ny['day'][8:10]}.{ny['day'][5:7]}) ב-${ny['price']:,.2f}, שהם {ny['local']:,.0f} ש״ח: "
            f"{abs(ny['gap']):.1f}% {side} הסגירה האחרונה בתל אביב. ").replace("מתחת ל הסגירה", "מתחת לסגירה")
    text += ("הפער קטן ביחס לתנודות הרגילות שלה, ולכן הצפי הוא הישארות בטווח של אחוז וחצי. " if direction == "flat" else
             "המחיר כאן נוטה להדביק את הפער. ")
    if ny.get("usedHit") is not None:
        text += (f"במבחן על {ny['used']} ימים שבהם היה פער כזה, התחזית לפיו צדקה ב-{round(ny['usedHit'])}% מהם, מול "
                 f"{round(ny['usedHabit'])}% להרגל של המניה באותם ימים.")
    return text


def early_words(o):
    """Why the trading outside regular hours makes the call, for the forecast's explanation."""
    when = "לפני הפתיחה בניו יורק" if o.get("k") == "pre" else "אחרי הנעילה בניו יורק"
    text = (f"{when} המניה זזה {pct(o['own'])} מול הסגירה" + (f" (${o['price']:,.2f})" if o.get("price") else "") if abs(o["own"]) >= 0.05
            else "מאז הסגירה בניו יורק המניה כמעט לא נסחרה")
    text += f", והחוזים העתידיים על הנאסד״ק {pct(o['future'])}. " if o.get("future") is not None else ". "
    text += "המחיר בפתיחה בדרך כלל הולך אחרי זה. "
    b = o.get("bin") or {"n": o["used"], "hit": o["usedHit"], "habit": o["usedHabit"]}
    text += (f"במבחן על {b['n']:,} ימים עם תנועה {'בסדר גודל כזה' if o.get('bin') else 'כזאת'} במניות האמריקאיות שברשימה, תחזית לפיה "
             f"צדקה ב-{round(b['hit'])}% מהם, מול {round(b['habit'])}% להרגל של המניות באותם ימים.")
    return text + (f" המניה הזאת נסחרת רק {o['young']} ימים ולא הייתה במבחן. על המניות הוותיקות הכלל עבד כמעט באותה מידה גם כשנלקחו "
                   f"רק שלושים הימים האחרונים שלהן." if o.get("young") else "")


def early_rules(study):
    """The moments outside regular hours whose rule is still ahead of the habit in last night's grading (model.outside_study)."""
    return {m: v for m, v in ((study or {}).get("outside") or {}).items() if v.get("on") and v.get("fit")}


def early_call(rules, now, closes, mine, future, ticker=None):
    """The call for a New York stock's coming session from its price outside regular hours and the index futures, or
    None. Both are needed: the rule was graded on days that had both. closes: its daily closes; mine: its price since
    the last one, if any; future: percent since that close. Only for the stocks it was graded on, and for a young one
    (Anthropic, listed on Nov 19) from its twentieth session on, as long as its own calls keep up (model.young_calls)."""
    rec = rules.get(outside.moment(now)) or rules.get("night")
    if not rec or future is None or not (mine or {}).get("p"):
        return None
    young = ticker not in rec.get("of", (ticker,))
    if young and (len(closes) < fmodel.OUT_YOUNG or not ((rec.get("young") or {}).get(ticker) or {}).get("on")):
        return None
    own = mine["pc"]
    r = fmodel._ret(fmodel.np.array([c for _, c in closes], dtype=float))
    got = fmodel.outside_call(own, future, fmodel.ewma_vol(fmodel.np.append(r, 0.0))[-1], rec)
    return got and dict(got, own=own, future=future, price=(mine or {}).get("p"), k=(mine or {}).get("k"),
                        **{k: rec[k] for k in ("used", "usedHit", "usedHabit")}, **({"young": len(closes)} if young else {}))


def coming_session(ticker, now):
    """The date of the session a call made now is about: today's until its close is final, else the next one. Weekends are
    known for both markets, holidays for New York's alone."""
    suffix = ".TA" if ticker.endswith(".TA") else ""
    d = now.astimezone(MARKET_CLOSE[suffix][0])
    if not no_session(d.date(), suffix) and now >= _settled_time(d, suffix):
        d += timedelta(days=1)
    while no_session(d.date(), suffix):
        d += timedelta(days=1)
    return d.date()


def no_session(d, suffix):
    return d.weekday() > 4 or (not suffix and d in outside.calendar(d.year)[0])


def results_within(suffix, day, due):
    """Does one of the five sessions from day on react to the company's next results? due: (their date, "before" or "after": the
    open or the close, or None). None: it does, and of a company in Tel Aviv nothing was measured on such a week."""
    if not due or not due[0]:
        return False
    last, left = day, ranges.WEEK_DAYS - 1
    while left:
        last += timedelta(days=1)
        left -= not no_session(last, suffix)
    told = datetime.fromisoformat(due[0][:10]).date()
    if told < day or told > last or (told == last and due[1] == "after"):
        return False
    return None if suffix else True


def reach_now(ticker, closes, now, study, results="", own=None, future=None, gap=None, due=None):
    """Between which two prices the coming session is expected to close, 80 times of 100 (ranges.py): {"d": its day, "ref": the
    close before it, "lo", "hi": percent from there, "pLo", "pHi": the prices, "why", "v": its usual day, which the forecast of the
    rest of the day goes by (nowcast.py)}, or None. closes: the daily ones, dividends taken out. results: "out" when that session
    reacts to results already published, "due" when they come before it, "" on any other day, None when that is not known; due: when
    the next ones come (results_within), for "week", the range of the fifth close from then. own, future: the moves outside regular
    hours since that close; gap: Elbit's from its price in New York, as dual_now measured it."""
    st = (study or {}).get("reach") or {}
    suffix, day = ".TA" if ticker.endswith(".TA") else "", coming_session(ticker, now)
    past = [(t, c) for t, c in closes if t.date() < day]
    if not st.get("kinds") or len(past) < fmodel.OUT_YOUNG or results is None:
        return None
    last, ref = past[-1][0].date(), past[-1][1]
    r = fmodel._ret(fmodel.np.array([c for _, c in past], dtype=float))
    vol = fmodel.ewma_vol(fmodel.np.append(r, 0.0))[-1]
    rec = (((study or {}).get("outside") or {}).get(outside.moment(now) or "night") or {}) if not suffix else {}
    watched = ticker in rec.get("of", ()) or ((rec.get("young") or {}).get(ticker) or {}).get("on")       # a young one whose price outside hours says nothing goes by its days
    got = ranges.expected(st, vol, ranges.kind_of(ticker, (day - last).days, results), rec if watched and results != "due" else None, own, future,
                          ((study or {}).get("dual") or {}).get(ticker), None if gap is None else 100 * math.log1p(gap / 100))
    priced = lambda g: dict(g, pLo=round(ref * (1 + g["lo"] / 100), 2), pHi=round(ref * (1 + g["hi"] / 100), 2))
    told = results == "out" or results_within(suffix, day, due)
    far = None if told is None or (told and suffix) else ranges.expected_week(st, vol, told)
    return got and dict(priced(got), d=day.isoformat(), ref=round(ref, 2), **({"v": round(float(vol), 3)} if len(past) >= nowcast.AGE else {}),
                        **({"week": priced(far)} if far else {}))


def whole_session(suffix, t):
    """(market, minute of the day by the exchange's clock, minute of its last trade) at a moment inside a whole session, or None: the
    eves of holidays in New York and the Fridays of Tel Aviv are shorter, and were not measured (nowcast.py)."""
    z = t.astimezone(MARKET_CLOSE[suffix][0])
    m, name = z.hour * 60 + z.minute, "ta" if suffix else "us"
    whole = z.weekday() < 4 if suffix else not no_session(z.date(), "") and outside.close_hour(z.date()) == 16
    return (name, m, nowcast.ENDS[name]) if whole and nowcast.STARTS[name] <= m < nowcast.ENDS[name] else None


def rest_of_day(s, suffix, now, study):
    """Where this stock is likely to end the day, from where it stands (nowcast.py): {"up", "at": the time of the price it goes by, and
    "lo", "hi", "pLo", "pHi" where the past bore out the two prices as well}, or None: only inside a whole session, by a price of
    today, and in a market where the past bore it out."""
    r, at = s.get("reach") or {}, s.get("priceAt")
    got = whole_session(suffix, parse_iso(at)) if at and now - parse_iso(at) < timedelta(minutes=45) and whole_session(suffix, now) else None
    st = (((study or {}).get("now") or {}).get(got[0]) or {}) if got else {}
    if not st.get("ok") or not r.get("v") or s.get("barDate") != r.get("d") or not isinstance(s.get("changePct"), (int, float)) \
            or parse_iso(at).astimezone(MARKET_CLOSE[suffix][0]).date().isoformat() != r["d"] or r.get("why") == "results":
        return None                              # a day of results goes on more than others do: on 44 of them it was too sure
    a = nowcast.ahead(st, got[1], s["changePct"], r["v"], got[2])
    if not st.get("okHold"):                     # the chance was borne out there, the two prices were not
        return {"up": a["up"], "at": at, "d": r["d"]}
    return dict(a, at=at, d=r["d"], **{k: round(r["ref"] * (1 + a[v] / 100), 2) for k, v in (("pLo", "lo"), ("pHi", "hi"))})


def daily_book(closes):
    """[(time, close)] in the form the research bars have: {"d": [ISO dates], "c": [closes]}, one close a day."""
    by = {aware(t).date().isoformat(): c for t, c in closes}
    return {"d": sorted(by), "c": [round(by[d], 4) for d in sorted(by)]}


def kept_book(got, before, intraday=True):
    """A fetch's closes as a book, with the finished sessions it lost and an earlier fetch had. On Dec 23 the feed
    had Elbit's New York close of Dec 22 at 01:15 in Israel and no longer at 09:00, when the day's call is made."""
    closes = [(aware(t), c) for t, c in got[0]]
    late = [(aware(t), c) for t, c in got[2]] if intraday and len(got) > 2 else []
    seen = dict(list(zip(before["d"], before["c"]))[-15:]) if before else {}
    return daily_book(safe(merge_bars, closes, late, seen, default=closes))


def dual_rules(study):
    """The New York rule per ticker, where last night's grading still has it ahead of the habit (model.dual_study)."""
    return {t: v for t, v in ((study or {}).get("dual") or {}).items() if v.get("on") and v.get("fit")}


def resolve_forecasts(forecasts, prices, now, weights, bars=None):
    """Judge each open forecast against the close of the first session that opened after it was made, once
    that session has ended, and learn from the result. bars: {stock id: (ticker suffix, daily closes)}."""
    for f in forecasts:
        if f.get("outcome") or f["stockId"] not in prices or f["stockId"] not in (bars or {}):
            continue
        suffix, closes = bars[f["stockId"]]
        w = judge_window(f, closes, suffix, now)
        if not w:
            continue
        ref, ref_date, price, target = w
        h = int(f.get("horizonDays") or 1)
        ok = _outcome(f["dir"], (price / ref - 1) * 100, h)
        f.update(outcome="correct" if ok else "wrong", priceAt=round(ref, 2), barDate=ref_date,
                 priceAfter=round(price, 2), targetDate=target, resolvedAt=iso(now))
        paid = paid_between(f["stockId"], ref_date, target)
        if paid:                                  # priceAt is then the close less the dividend, like the exchange's base price
            f["div"] = round(paid, 3)
        grade_extras(f, ref, price, h)
        if news_dir(f) and h == 1:                # only a direction named by the news teaches about a signal
            w = weights.setdefault(f.get("signal") or "other", {"n": 0, "ok": 0})
            w["n"] += 1
            w["ok"] += int(bool(news_ok(f)))
    if drop_duplicates(forecasts):
        rebuild_weights(forecasts, weights)


def accuracy_for(forecasts, stock_id):
    done = [f for f in forecasts if f["stockId"] == stock_id and f.get("outcome") and f["dir"] != "flat"
            and int(f.get("horizonDays") or 1) == 1 and f.get("basis") not in RULE_BASES]
    return sum(f["outcome"] == "correct" for f in done) / len(done) if len(done) >= 10 else None


def add_lesson(lessons, lid, now, title, what, fix, stock_id=None, sig=1, cat="general"):
    """Lessons are written by the scanner itself whenever it changes how it works. sig: how much the
    lesson matters (1 small, 2 meaningful, 3 major); cat: miss, search, weights, tuning, reaction, calibration."""
    if any(x["id"] == lid for x in lessons):
        return
    item = {"id": lid, "at": iso(now), "title": title, "what": what, "fix": fix, "auto": True, "sig": sig, "cat": cat}
    if stock_id:
        item["stockId"] = stock_id
    lessons.insert(0, item)


LATE_SHOWN = 12           # "found late" lessons kept at most


def trim_lessons(lessons):
    """The lessons kept and shown, newest first. Of the "found late" lessons at most one a stock a day and
    LATE_SHOWN in all: on Dec 21 they were 59 of the 80 shown, 33 of them about one company."""
    out, seen = [], set()
    for x in lessons:
        x["what"] = whole_words(x.get("what") or "")
        if 'החיפוש ""' in (x.get("fix") or ""):          # four written before Dec 22, when there was no search to name
            x["fix"] = "הידיעה הגיעה ממקור שנקרא במלואו ולא מחיפוש, ולכן לא השתנה דבר בחיפוש."
        if x["id"].startswith("l-late-"):
            if (x.get("fix") or "").startswith("המקור הזה נסרק עכשיו"):        # written before Dec 22: nothing had changed
                x["fix"] = "לא נמצא חיפוש חדש להוסיף. האיחור נרשם בלוח \"מנוע החיפוש\"."
            key = (x.get("stockId"), x["at"][:10])
            if key in seen or len(seen) >= LATE_SHOWN:
                continue
            seen.add(key)
        out.append(x)
    return out[:80]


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
                   f"מתוך {c} תחזיות.", sig=2, cat="tuning")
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
                           f"האות נספר עכשיו פי {m:.2f} בחישוב הציון.", sig=2, cat="weights")
            w["band"] = band


def calibrate(forecasts, model, lessons, now):
    """If confident calls are right less often than hesitant ones, stop sounding confident."""
    done = [f for f in forecasts if f.get("outcome") and f["dir"] != "flat" and int(f.get("horizonDays") or 1) == 1
            and f.get("basis") not in RULE_BASES]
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
                   "עד שהיחס יתהפך, אף תחזית לא מוצגת בביטחון של מעל 55%.", sig=2, cat="calibration")
    elif a_hi >= a_lo + 0.05 and model.get("confCap"):
        model["confCap"] = None
        add_lesson(lessons, f"l-conf-free-{len(hi)}", now, "הוסרה ההגבלה על רמת הביטחון",
                   f"תחזיות בביטחון גבוה חזרו לפגוע יותר ({round(a_hi * 100)}% מול {round(a_lo * 100)}%).",
                   "רמת הביטחון שוב נקבעת לפי עוצמת האותות.", sig=1, cat="calibration")
    return model.get("confCap")


SEED_LESSONS = [{
    "id": "l-2026-12-07-leader-statement", "at": "2026-12-07T12:00:00Z", "stockId": "ant",
    "title": "הצהרה פומבית של מנכ\"ל הזיזה את המניה והתפספסה",
    "what": "מנכ\"ל Anthropic פרסם ב-X תמיכה בהשהיה עולמית מותנית של פיתוח AI, המניה ירדה בכ-6%, והבוט לא דיווח על כך.",
    "fix": "בכל סריקה מחפשים הצהרות של מנכ\"ל, מייסדים ובעלי שליטה (פוסטים, ראיונות, עדויות), והן מסווגות כסוג אירוע נפרד שמקפיץ התראה.",
}]


def deep_link(arg):
    """Buttons on the site open the bot with a start code (t.me/<bot>?start=<code>), which Telegram sends as
    "/start <code>". Codes use only letters, digits, _ and -: names are in base64."""
    import base64
    kind, _, rest = arg.partition("_")
    try:
        if kind == "add":
            return "/add " + base64.urlsafe_b64decode(rest + "=" * (-len(rest) % 4)).decode("utf-8")
        if kind in ("rm", "mute", "unmute", "alerts", "quiet"):     # quiet_0000_0700, quiet_off
            return {"rm": "/remove ", "mute": "/mute ", "unmute": "/unmute ", "alerts": "/alerts ", "quiet": "/quiet "}[kind] + rest
        if kind == "pa":                      # pa_<id>_<u|d>_<price, with p for the decimal point>
            sid, side, price = rest.rsplit("_", 2)
            return f"/alert {sid} {'above' if side == 'u' else 'below'} {price.replace('p', '.')}"
    except Exception:
        return ""
    return ""


def bot_name(state, today):
    """The bot's username, for the site's buttons; asked of Telegram once a day."""
    token = secret("TELEGRAM_TOKEN")
    if not token:
        return None
    cached = state.get("tgBot") or {}
    if cached.get("day") == today and ("to" in cached or not tg_chat()):
        return cached.get("name")
    r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=20)
    name = r.json().get("result", {}).get("username") if r.status_code == 200 else None
    state["tgBot"] = {"day": today, "name": name}
    # whose chat the alerts go to, by first name only, so the site can show it and a wrong owner is seen
    chat = tg_chat()
    if chat:
        c = requests.get(f"https://api.telegram.org/bot{token}/getChat", timeout=20, params={"chat_id": chat})
        res = c.json().get("result", {}) if c.status_code == 200 else {}
        state["tgBot"]["to"] = res.get("first_name") or res.get("title") or None
    return name


PUSH_MAX = 3          # phones that get web push
PUSH_PER_RUN = 6      # alerts pushed per scan; the rest stay in Telegram and on the site
SITE_URL = os.environ.get("SITE_URL") or "https://orvaserman.github.io/stock-watch/"


def push_text(block):
    """An alert block (Telegram HTML) as a notification: first line is the title, the rest the body."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", block)).strip()
    title, _, body = plain.partition("\n")
    body = re.sub(r"\n?🔗.*$", "", body.strip(), flags=re.S).strip()
    return {"title": title.strip()[:120] or "מעקב מניות", "body": body[:300], "url": SITE_URL}


def push_all(state, blocks):
    """Send each alert to every subscribed phone. Phones whose push service says gone are dropped.
    Returns True if at least one message was delivered."""
    token = secret("TELEGRAM_TOKEN")
    subs = state.get("push") or []
    if not token or not subs or not blocks:
        return False
    msgs = [push_text(b) for b in blocks[:PUSH_PER_RUN]]
    if len(blocks) > PUSH_PER_RUN:
        msgs[-1]["body"] = (msgs[-1]["body"] + f"\nועוד {len(blocks) - PUSH_PER_RUN} התראות באתר ובטלגרם.").strip()
    keep, ok = [], False
    for sub in subs:
        gone = False
        for m in msgs:
            code = safe(webpush.send, requests.post, sub, m, token, SITE_URL, default=0) or 0
            if code in (404, 410):
                gone = True
                break
            ok = ok or 200 <= code < 300
        if not gone:
            keep.append(sub)
    state["push"] = keep
    if ok:
        state["lastPush"] = iso(datetime.now(timezone.utc))
    return ok


def handle_commands(watch, state):
    """Add or remove stocks from Telegram: /add <name>, /remove <name>, /list. Returns True if the list changed."""
    changed = False
    for uid, text in safe(fetch_commands, state.get("tgOffset", 0), default=[]) or []:
        state["tgOffset"] = max(state.get("tgOffset", 0), uid)
        if TG["claimed"]:
            TG["claimed"] = False
            safe(say, "מחובר ✅ מעכשיו ההתראות של מעקב מניות יגיעו לכאן.\n"
                                "פקודות: /list, /add <שם חברה>, /remove <שם>, /mute <שם>, /unmute <שם>, "
                                "/alert <שם> above|below <מחיר>, /quiet 00:00 07:00 (שעות שקט) או /quiet off, "
                                "/open off (בלי ההודעה שלפני הפתיחה בניו יורק).\n"
                                "התראה על ידיעה ישנה או לא נכונה? משיבים עליה במילה \"ישן\" או \"שגוי\", והיא יוצאת מהתחזית. "
                                "רק העברית לא טובה? משיבים \"תרגום\", והיא תנוסח מחדש.")
        said = amend.parse(text)
        if said:                                # the owner marks an alert as old or wrong: see amend.py
            at, names = datetime.now(timezone.utc), dict({s["id"]: s["name"] for s in watch["stocks"]}, macro="מאקרו")
            word = said[1].lower()
            sid = next((s["id"] for s in watch["stocks"] if word and word in (s["name"].lower(), s["id"], s.get("display", "").lower(), (s.get("nameEn") or "").lower())),
                       "macro" if word == "מאקרו" else None)
            pairs = amend.which(state.get("toldLog"), state.get("updates") or [], said[2], sid, at) if sid or said[2] else []
            if len(pairs) == 1:
                state["marks"] = amend.mark(pairs, said[0], state.get("marks"), iso(at))
                if said[0] == "wrong":              # the true report of it may still come, and is to ring
                    state["toldStories"] = [x for x in state.get("toldStories") or [] if x != pairs[0][1].get("story")]
            back = amend.answer(pairs, said[0], state.get("marks"), at, names)
            if back:
                safe(say, back)
            continue
        cmd, _, arg = text.partition(" ")
        cmd, arg = cmd.lower().split("@")[0], arg.strip()
        if cmd == "/start" and arg:
            cmd, _, arg = deep_link(arg).partition(" ")
            arg = arg.strip()
        stocks = watch["stocks"]

        def find(a):
            a = a.lower()
            return next((s for s in stocks if a in (s["name"].lower(), s["id"], s.get("display", "").lower(),
                                                     (s.get("nameEn") or "").lower())), None)
        if cmd in ("/mute", "/unmute") and arg:
            st = find(arg)
            if st:
                st["muted"] = cmd == "/mute"
                changed = True
                safe(say, f"{st['name']}: " + ("התראות מושתקות. המניה נשארת במעקב ובסיכומים."
                                                          if st["muted"] else "ההתראות חזרו."))
            continue
        if cmd == "/quiet":
            want = notify.parse_quiet(arg)
            if want:
                state["quiet"] = want
            win = notify.quiet_window(state.get("quiet"))
            if arg and not want:
                safe(say, "לא הבנתי את השעות. לדוגמה: /quiet 23:30 07:00, או /quiet off לביטול.")
            elif win:
                safe(say, f"שעות שקט: {notify.hhmm(win[0])} עד {notify.hhmm(win[1])}. מה שיקרה בזמן הזה יגיע בהודעה אחת "
                          "כשהן נגמרות. התראות מחיר שהגדרת נשלחות תמיד. לביטול: /quiet off")
            else:
                safe(say, "שעות השקט כבויות: כל התראה תישלח מיד, גם בלילה. להפעלה: /quiet 00:00 07:00")
            continue
        if cmd == "/open":
            if arg.lower() in ("on", "off"):
                state["preopen"] = dict(state.get("preopen") or {}, off=arg.lower() == "off")
            safe(say, "ההודעה שלפני הפתיחה בניו יורק כבויה. התחזית ממשיכה להופיע ולהיבדק באתר. להפעלה: /open on" if (state.get("preopen") or {}).get("off") else
                 "ההודעה שלפני הפתיחה בניו יורק פועלת: כל יום מסחר, כ-20 דקות לפני הפתיחה. לכיבוי: /open off")
            continue
        if cmd == "/alert" and arg:
            parts = arg.split()
            st = find(parts[0]) if parts else None
            try:
                side, price = parts[1], float(parts[2])
            except (IndexError, ValueError):
                st = None
            if st and side in ("above", "below") and price > 0:
                st.setdefault("alerts", []).append({"side": side, "price": price})
                st["alerts"] = st["alerts"][-5:]
                changed = True
                safe(say, f"{st['name']}: התראה כשהמחיר {'יעלה מעל' if side == 'above' else 'ירד מתחת ל'} {price:g}.")
            continue
        if cmd == "/alerts" and arg:
            st = find(arg)
            if st and st.get("alerts"):
                st["alerts"] = []
                changed = True
                safe(say, f"{st['name']}: התראות המחיר נמחקו.")
            continue
        if cmd == "/push" and arg:
            if arg.lower() == "off":
                state["push"] = []
                safe(say, "ההתראות לטלפון כבויות. אפשר להפעיל שוב מהאתר.")
                continue
            sub = webpush.parse_code(arg)
            if not sub:
                safe(say, "הקוד לא נקרא. פותחים את האתר מהמסך הראשי של הטלפון ולוחצים שוב על התראות לטלפון.")
                continue
            subs = [x for x in (state.get("push") or []) if x["endpoint"] != sub["endpoint"]]
            state["push"] = (subs + [sub])[-PUSH_MAX:]
            ok = push_all(state, ["✅ <b>התראות לטלפון פועלות</b>\nמעכשיו כל התראה חשובה תגיע גם ישר לטלפון, גם כשהאתר סגור."])
            safe(say, "הטלפון נרשם ✅ שלחתי אליו התראת בדיקה." if ok else
                 "הטלפון נרשם, אבל התראת הבדיקה לא נמסרה. כדאי לפתוח את האתר מהמסך הראשי ולהירשם שוב.")
            continue
        if cmd == "/list":
            safe(say, "במעקב: " + ", ".join(s["name"] for s in stocks))
        elif cmd == "/remove" and arg:
            hit = [s for s in stocks if arg.lower() in (s["name"].lower(), s["id"], s.get("display", "").lower(),
                                                        (s.get("nameEn") or "").lower())]
            if hit:
                watch["stocks"] = [s for s in stocks if s is not hit[0]]
                changed = True
                safe(say, f"{hit[0]['name']} הוסרה מהמעקב.")
            else:
                safe(say, f"לא מצאתי את \"{arg}\" ברשימה. /list מציג את השמות.")
        elif cmd == "/add" and arg:
            found = safe(fetch_symbol, arg)
            sym = found["symbol"] if found else ""
            sid = re.sub(r"[^a-z0-9]+", "-", (sym or arg).lower()).strip("-") or hashlib.sha1(arg.encode()).hexdigest()[:8]
            if any(s["id"] == sid for s in stocks):
                safe(say, f"{arg} כבר במעקב.")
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
            safe(say, f"{arg} נוספה למעקב" + (f" ({sym})." if found else ", בלי מחיר: לא נמצא סימול."))
    return changed


# ---------------------------------------------------------------------------------------------
# Daily goal: get measurably better. Each night the scanner takes a snapshot of how well it is doing
# against naive rules that need no news at all, so "better" means beating them, not just a number.

KPI_SESSIONS = 20        # the daily score is taken over the judged next-day calls of the latest sessions this many
KPI_BOOT = 400           # resamples of whole sessions for the interval around the edge


def _correct(direction, chg):
    return chg > 0.5 if direction == "up" else chg < -0.5 if direction == "down" else abs(chg) <= 1.5


def _edge_interval(done, chg, snap, now):
    """A 90% interval around the bot's edge over the best simple rule, from resampling whole sessions: calls
    made the same day move together, so twelve calls on one day are closer to one case than to twelve."""
    rule = next(k for k in ("baseUp", "baseFlat", "baseMom") if snap.get(k) == snap["best"])
    by = {}
    for f, c in zip(done, chg):
        if rule == "baseMom" and f.get("chg") is None:
            continue
        base = _correct("up" if rule == "baseUp" else "flat" if rule == "baseFlat" else
                        ("up" if f["chg"] > 0 else "down"), c)
        by.setdefault(f.get("targetDate") or f["at"][:10], []).append((f["outcome"] == "correct") - bool(base))
    days = list(by.values())
    if len(days) < 2:
        return None, None
    rnd = random.Random(snap["date"])
    edges = []
    for _ in range(KPI_BOOT):
        pick = [x for _ in days for x in rnd.choice(days)]
        edges.append(100 * sum(pick) / len(pick))
    edges.sort()
    return round(edges[int(0.05 * KPI_BOOT)]), round(edges[int(0.95 * KPI_BOOT) - 1])


def kpi_snapshot(forecasts, search, paper_sum, lessons, model, now):
    done = sorted([f for f in forecasts if f.get("outcome") and int(f.get("horizonDays") or 1) == 1
                   and f.get("priceAfter") and f.get("priceAt")], key=lambda f: f["at"])
    day = lambda f: f.get("targetDate") or f["at"][:10]
    keep = set(sorted({day(f) for f in done})[-KPI_SESSIONS:])
    done = [f for f in done if day(f) in keep]
    n = len(done)
    snap = {"date": now.astimezone(IL).date().isoformat(), "n": n, "sessions": len(keep)}
    if n:
        chg = [(f["priceAfter"] / f["priceAt"] - 1) * 100 for f in done]
        snap["hit"] = round(100 * sum(f["outcome"] == "correct" for f in done) / n)
        snap["baseUp"] = round(100 * sum(_correct("up", c) for c in chg) / n)        # always "up"
        snap["baseFlat"] = round(100 * sum(_correct("flat", c) for c in chg) / n)    # always "no direction"
        mom = [(f, c) for f, c in zip(done, chg) if f.get("chg") is not None]       # repeat yesterday's move
        if len(mom) >= 10:
            snap["baseMom"] = round(100 * sum(_correct("up" if f["chg"] > 0 else "down", c) for f, c in mom) / len(mom))
        snap["best"] = max(v for k, v in snap.items() if k.startswith("base"))
        snap["edge"] = snap["hit"] - snap["best"]
        snap["edgeLow"], snap["edgeHigh"] = _edge_interval(done, chg, snap, now)
        news = [(f, c) for f, c in zip(done, chg) if news_dir(f)]
        snap["newsN"] = len(news)
        if news:                               # does reading the news add anything? the same calls, always "up"
            snap["newsHit"] = round(100 * sum(bool(news_ok(f)) for f, _ in news) / len(news))
            snap["newsUp"] = round(100 * sum(_correct("up", c) for _, c in news) / len(news))
            snap["newsEdge"] = snap["newsHit"] - snap["newsUp"]
        # what could have been caught: from the first price after the call to the close, in the news's direction
        trd = [f["trd"] * (1 if news_dir(f) == "up" else -1) for f, _ in news if f.get("trd") is not None]
        snap["trdN"] = len(trd)
        if trd:
            snap["trdAvg"] = round(sum(trd) / len(trd), 2)
            snap["trdPos"] = round(100 * sum(t > 0 for t in trd) / len(trd))
        snap["trust"] = round(100 * news_trust(forecasts))
        strong = [f for f in done if f.get("basis") == "base" and (f.get("confidence") or 0) >= STRONG_CONF]
        snap["strongN"] = len(strong)
        if strong:                             # the calls the site marks as strong, judged on their own
            snap["strongHit"] = round(100 * sum(f["outcome"] == "correct" for f in strong) / len(strong))
        ny = [(f, c) for f, c in zip(done, chg) if f.get("basis") == "newyork" and f.get("without")]
        if ny:                                 # the New York rule live, against what would have been said without it
            snap["nyN"], snap["nyHit"] = len(ny), sum(f["outcome"] == "correct" for f, _ in ny)
            snap["nyWithout"] = sum(bool(_correct(f["without"], c)) for f, c in ny)
        out = [(f, c) for f, c in zip(done, chg) if f.get("basis") == "outside" and f.get("without")]
        if out:                                # the same for the calls from New York's trading outside regular hours
            snap["outN"], snap["outHit"] = len(out), sum(f["outcome"] == "correct" for f, _ in out)
            snap["outWithout"] = sum(bool(_correct(f["without"], c)) for f, c in out)
        d = [f for f in done if f["dir"] != "flat"]
        snap["dirN"] = len(d)
        if d:
            snap["dirHit"] = round(100 * sum(f["outcome"] == "correct" for f in d) / len(d))
            snap["confAvg"] = round(sum(f.get("confidence", 50) for f in d) / len(d))
            snap["calGap"] = snap["confAvg"] - snap["dirHit"]          # positive: sounds surer than it is
    if search:
        snap["found"] = (search.get("found") or {}).get("min")
    if paper_sum:
        st = paper_sum["strategies"]
        snap["paper"] = {k: v["ret"] for k, v in st.items()}
    snap["lessons"] = sum(1 for l in lessons if l["at"][:10] == now.date().isoformat())
    snap["params"] = dict(model.get("params") or {})
    return snap


def shekels(x, signed=False):
    """₪1,234 for messages, with the sign kept next to the number in right-to-left text."""
    body = f"{abs(x):,.0f} ₪"
    return ("\u2066" + ("-" if x < 0 else "+" if signed else "") + body + "\u2069")


def focus_for(snap):
    """The weakest area today becomes tomorrow's stated goal."""
    if not snap.get("n") or snap["n"] < 15:
        return "לאסוף עוד תחזיות שנבדקו: עד 15 אין מספיק כדי לדעת אם יש שיפור"
    if snap.get("newsN", 0) >= 10 and snap.get("newsEdge", 0) < 0:
        return (f"שהתחזיות מחדשות יעקפו את \"תמיד עלייה\" על אותם ימים (עכשיו {snap['newsHit']}% מול "
                f"{snap['newsUp']}%): לבדוק איזה סוג ידיעה מוביל לטעויות")
    if snap.get("edgeLow") is not None and snap["edgeLow"] <= 0 <= snap["edgeHigh"] and snap.get("edge", 0) >= -5:
        return (f"לאסוף עוד ימי מסחר: על {snap.get('sessions')} ימים אי אפשר עדיין להבדיל בין הבוט לכלל הנאיבי "
                f"(הפער בטווח {signed(snap['edgeLow'])} עד {signed(snap['edgeHigh'])} נקודות)")
    if snap.get("edge", 0) < -5:
        return f"לעבור את הכלל הנאיבי הטוב ביותר ({snap['best']}% פגיעה) בכלל התחזיות"
    if snap.get("calGap", 0) > 10:
        return f"להוריד ביטחון: התחזיות נשמעות בטוחות ב-{snap['calGap']} נקודות יותר ממה שהן פוגעות"
    if (snap.get("lag") or 0) > 2:
        return f"למצוא חדשות מהר יותר: עיכוב חציוני של {snap['lag']} שעות"
    return "לשמור על היתרון מול הכללים הנאיביים ולהגדיל את מספר התחזיות שנבדקו"


def study_lines(study):
    """What the nightly study of years of bars found, in two plain lines."""
    if not study or not study.get("grades"):
        return []
    g = {(x["market"], x["variant"]): x for x in study["grades"]}
    out = [f"• נבדקו {study['stockDays']:,} ימי מסחר של {study['stocks']} מניות, כל חודש רק לפי מה שהיה ידוע לפניו"]
    parts = []
    for m, name in (("ta", "ת\"א"), ("us", "ארה\"ב")):
        x = g.get((m, "morning"))
        if x:
            parts.append(f"{name} {x['hit']}% מול {x['habit']}% להרגל של המניה")
    if parts:
        won = [k for k in study.get("promoted") or []]
        out.append("  לפני הפתיחה, מחירי העבר " + ("עברו את הרף (עוד לא מחוברים לתחזית החיה): " if won else "לא נתנו יתרון: ")
                   + ", ".join(parts))
    return out


NEWS_MIN_DAYS = 10        # different sessions the event study needs before its numbers are quoted or used


def dual_lines(study, snap=None):
    """The one price rule that does help: the same company's price in New York. Said with what it is not."""
    out = []
    live = (f". בתחזיות אמיתיות עד עכשיו: {snap['nyHit']} מתוך {snap['nyN']} פגעו, בלי הכלל היו {snap['nyWithout']}"
            if (snap or {}).get("nyN") else "")
    for t, v in ((study or {}).get("dual") or {}).items():
        name = {"ESLT.TA": "אלביט"}.get(t, t)
        out.append(f"• {name}: המחיר בניו יורק אחרי הסגירה כאן. ב-{v['used']} ימים עם פער, תחזית לפיו צדקה ב-{v['usedHit']}% מול "
                   f"{v['usedHabit']}% להרגל" + (". בשימוש בתחזית" if v.get("on") else ". לא בשימוש: היתרון לא נשמר בימים האחרונים")
                   + f". רוב הפער נסגר בפתיחה ({signed(v['toOpen'], 1, '%')} מתוך {signed(v['toOpen'] + v['afterOpen'], 1, '%')} בממוצע), "
                     f"ולכן זה משפר את התחזית ולא נותן עסקה" + live)
    return out


def early_lines(study, snap=None):
    """What New York's trading outside regular hours is worth at the time the daily calls are made."""
    v = ((study or {}).get("outside") or {}).get("night")
    if not v:
        return []
    live = (f". בתחזיות אמיתיות עד עכשיו: {snap['outHit']} מתוך {snap['outN']} פגעו, בלי הכלל היו {snap['outWithout']}"
            if (snap or {}).get("outN") else "")
    return [f"• מניות אמריקאיות: המסחר אחרי הנעילה והחוזים העתידיים. ב-{v['used']:,} ימים שבהם היה בהם מידע, תחזית לפיהם צדקה "
            f"ב-{v['usedHit']}% מול {v['usedHabit']}% להרגל" + (". בשימוש בתחזית" if v.get("on") else ". לא בשימוש: היתרון לא נשמר") + live]


def filing_lines(study):
    f = (study or {}).get("filings") or {}
    e, o = (f.get("kinds") or {}).get("earnings"), f.get("ordinary")
    if not e or not o:
        return []
    return [f"• דיווחים רשמיים: ב-{e['n']} ימי תגובה לדוחות המניה נשארה בטווח של אחוז וחצי רק ב-{e['flat']}% מהם, מול "
            f"{o['flat']}% ביום רגיל. הכיוון היה הטלת מטבע, וביום שאחרי לא היה המשך ({e['nextSame']}%)"] + [
        f"• {FILING_WORDS.get(k, k)}: ב-{v['judged']} ימי תגובה המניה {'עלתה' if v['lean'] == 'up' else 'ירדה'} ב-"
        f"{v['leanHit']}% מהם, מול {v['habitHit']}% להרגל (טווח הרווח {v['gainLow']} עד {v['gainHigh']} נקודות). "
        f"מעכשיו דיווח כזה קובע את התחזית ליום התגובה" for k, v in filing_rules(study).items()]


def news_lines(research_info):
    """What the archive says about prices after news, in one line."""
    ns = (research_info or {}).get("news") or {}
    a, f = ns.get("announce") or {}, ns.get("follow") or {}
    if not a.get("rate") or not f.get("rate") or ns.get("followDays", 0) < NEWS_MIN_DAYS:
        return []                                # a handful of sessions is one market mood, not a finding
    return [f"• {ns['stories']:,} סיפורי חדשות בארכיון: ביום הידיעה המחיר זז בכיוון שלה ב-{a['rate']}% מ-{a['hit'] + a['opp']} "
            f"המקרים, וביום המסחר שאחרי ב-{f['rate']}% מ-{f['hit'] + f['opp']}. רק החלק השני יכול לעזור לתחזית"]


def reach_line(forecasts, now):
    """How many of the closes judged in the last day fell inside the range they were given with, and how many in all."""
    done = ranges.graded(forecasts)
    late = [f for f in done if f.get("resolvedAt") and now - parse_iso(f["resolvedAt"]) < timedelta(hours=24)]
    if not late:
        return []
    return [f"• הטווח הצפוי לסגירה: ביממה האחרונה {sum(f['in'] for f in late)} מתוך {len(late)} סגירות נפלו בתוכו"
            + (f", ומאז ההתחלה {round(100 * sum(f['in'] for f in done) / len(done))}% מ-{len(done)}" if len(done) > len(late) else "") + f" (המטרה: בערך {ranges.model.RANGE_IN}%)"]


def improvement_report(kpis, lessons, paper_sum, now, study=None, research_info=None, forecasts=()):
    """The nightly line-up: today against yesterday, what changed, tomorrow's goal. No model needed."""
    today = kpis[-1]
    prev = kpis[-2] if len(kpis) >= 2 else None

    def delta(key):
        if not prev or prev.get(key) is None or today.get(key) is None:
            return ""
        d = round(today[key] - prev[key], 1)
        return f" ({'+' if d > 0 else ''}{d:g})" if d else " (ללא שינוי)"

    out = [f"📈 <b>שיפור יומי · {now.astimezone(IL):%d.%m}</b>"]
    if today.get("n"):
        days = f" ({today['sessions']} ימי מסחר)" if today.get("sessions") else ""
        out.append(f"• פגיעה ב-{today['n']} התחזיות האחרונות שנבדקו{days}: <b>{today['hit']}%</b>{delta('hit')}")
        base = f"תמיד עלייה {today['baseUp']}%, תמיד ללא כיוון {today['baseFlat']}%"
        if today.get("baseMom") is not None:
            base += f", חזרה על אתמול {today['baseMom']}%"
        e = today["edge"]
        where = (f"מעל הטוב שבהם ב-{e} נקודות" if e > 0 else f"מתחת לטוב שבהם ב-{-e} נקודות" if e < 0
                 else "בדיוק כמו הטוב שבהם")
        if today.get("edgeLow") is not None:
            span = f"{signed(today['edgeLow'])} עד {signed(today['edgeHigh'])}"
            where += (f", ועדיין אי אפשר לדעת אם יש יתרון (טווח סביר: {span})"
                      if today["edgeLow"] <= 0 <= today["edgeHigh"] else f" (טווח סביר: {span})")
        out.append(f"• מול כללים נאיביים ({base}): {where}")
        if today.get("newsN"):
            out.append(f"• תחזיות שנשענות על חדשות: {today['newsHit']}% פגיעה מתוך {today['newsN']}. "
                       f"\"תמיד עלייה\" על אותן תחזיות בדיוק: {today['newsUp']}%")
            if today.get("trust") is not None:
                out.append(f"  לכן הביטחון בתחזית חדשות עומד עכשיו על {today['trust']}%, והוא יעלה רק אם הן יפגעו יותר")
        if today.get("trdN"):
            out.append(f"• מה אפשר היה לתפוס בפועל, מהמחיר הראשון אחרי התחזית עד הסגירה: {pct(today['trdAvg'])} בממוצע "
                       f"ב-{today['trdN']} תחזיות חדשות, {today['trdPos']}% מהן ברווח")
    else:
        out.append("• עוד אין תחזיות שנבדקו")
    out += reach_line(forecasts, now) + study_lines(study) + dual_lines(study, today) + early_lines(study, today) + filing_lines(study) + news_lines(research_info)
    if today.get("found") is not None:
        out.append(f"• ידיעה חשובה על חברה נמצאת בחציון {today['found']} דקות אחרי הפרסום{delta('found')}")
    if paper_sum:
        st = paper_sum["strategies"]
        main = st[paper_sum.get("primary", "follow")]
        out.append(f"• חשבון הדמה ({main['name']}): {shekels(main['value'])}, {shekels(main['pnlIls'], True)} "
                   f"({pct(main['ret'])}) אחרי עמלות של {shekels(main['fees'])}. מס שנצבר: {shekels(main['taxDue'])}")
        out.append(f"  קנה והחזק באותו זמן: {pct(st['hold']['ret'])} · {paper_sum['days']} ימי מסחר")
        fh = paper_sum.get("feeHurdle", {}).get("bank")
        if fh:
            out.append(f"  עלות קנייה ומכירה בבנק על פוזיציה של 10,000 ₪: כ-{fh['ILS']}% בת\"א, כ-{fh['USD']}% בארה\"ב")
        if not paper_sum["judging"]:
            out.append(f"  עוד מוקדם לשפוט: צריך {paper_sum['needDays']} ימי מסחר ו-{paper_sum['needTrades']} עסקאות סגורות")
    new = [l for l in lessons if l["at"][:10] == now.date().isoformat()]
    if new:
        out.append("<b>מה השתנה היום:</b>")
        out += [f"• {esc(clip(l['title'], 120))}" for l in sorted(new, key=lambda l: -l.get("sig", 1))[:4]]
    if prev and prev.get("params") and today.get("params") and prev["params"] != today["params"]:
        ch = [f"{PARAM_HE.get(k, k)} {prev['params'].get(k)}→{v}" for k, v in today["params"].items()
              if prev["params"].get(k) != v]
        out.append("• הגדרות שהשתנו: " + ", ".join(ch))
    out.append(f"🎯 <b>מטרה למחר:</b> {focus_for(today)}")
    return "\n".join(out)


def follow_tuesdays(tue, hist_by_id, now):
    """tuesday.record with what this scan knows of the stock: its closes, without the one that is not final yet."""
    _, closes = hist_by_id.get(tuesday.STOCK) or (None, [])
    if closes and now < _settled_time(closes[-1][0], ".TA"):
        closes = closes[:-1]
    return tuesday.record(tue, closes)


def paper_lessons(paper_sum, lessons, avoid, now):
    """Stocks where following the forecasts keeps losing money stop being traded by the simulator, and the
    reverse. Needs enough closed trades before it decides anything."""
    for sid, b in (paper_sum or {}).get("byStock", {}).items():
        if b["n"] < 8:
            continue
        bad = b["avgGross"] < 0 and b["avgNet"] < 0 and b["winRate"] < 40     # losing before costs too: the calls are wrong
        good = b["avgNet"] > 0 and b["winRate"] >= 55
        if bad and sid not in avoid:
            avoid.append(sid)
            add_lesson(lessons, f"l-paper-avoid-{sid}-{b['n']}", now, f"תיק הדמה מפסיק לסחור {b_(b['name'])}",
                       f"{b['n']} תחזיות כיוון שנסחרו בסימולציה: {b['winRate']}% רווחיות. ממוצע לפני עמלות: "
                       f"{signed(b['avgGross'], 2, '%')}. אחרי עמלות של ברוקר זול: {signed(b['avgNet'], 2, '%')}.",
                       "עד שהתחזיות למניה ישתפרו, האסטרטגיות לא סוחרות בה. אסטרטגיית הראיות ממשיכה, כדי לראות מתי זה משתנה.",
                       stock_id=sid, sig=2, cat="trading")
        elif good and sid in avoid:
            avoid.remove(sid)
            add_lesson(lessons, f"l-paper-back-{sid}-{b['n']}", now, f"תיק הדמה חוזר לסחור {b_(b['name'])}",
                       f"{b['winRate']}% רווחיות, ממוצע {signed(b['avgNet'], 2, '%')} אחרי עמלות.", "המניה חזרה לסימולציה.",
                       stock_id=sid, sig=1, cat="trading")
    return avoid


BACKFILL_DAYS = 180       # how far back old headlines are collected
BACKFILL_WINDOW = 7       # days searched in one request
BACKFILL_PER_SCAN = 4     # requests a scan, so the news source is not leaned on
BACKFILL_SPARE = 8        # model calls left untouched for today's live news
BACKFILL_KEEP = 12        # stories kept from one stock-week: the best sources, one headline a story
LATE_DAILY = 10           # calls a day for the past of a stock that was added later, one a scan and at any hour
LATE_RETELL = 8           # weeks of it, after which the stock's analysis is written again


def late_retell(bf, analysis):
    """The stocks whose analysis was written before their last months were collected, marked to be written again.
    They stay on the list until that has happened: the writer may be asleep, or the model down."""
    out = [sid for sid, x in (bf.get("late") or {}).items() if x["k"] >= LATE_RETELL and sid not in bf.get("retold", [])
           and analysis.get(sid) and not any(e["stockId"] == sid for e in bf.get("queue") or [])]
    for sid in out:
        analysis[sid]["v"] = 0
    return out


def backfill_step(bf, stocks, stocks_by_id, now, today, begun=None):
    """Old headlines, so the bot can learn how prices behaved after hundreds of past stories instead of
    waiting for new ones. A scan searches a few stock-weeks further back and queues the best headlines; the
    language model reads the queue as its spare budget allows, and what it read goes to the archive. Nothing
    moves further back while headlines wait to be read, so no week is skipped unread. Old stories never reach
    the live list, the alerts or the score. Returns (state, events for the archive).
    The walk goes week by week over the stocks it began with ("order"). One added later walks its own past from the
    newest week on ("late": weeks done, and the day it starts from, three days before it was first seen, where the live
    search takes over), before them. Until Dec 28 2026 a new stock only lengthened the round: the others' weeks
    moved under the count, and its own last months were never searched. Xtend's first analysis said that the company
    had reported nothing lately. begun: the stocks the walk has been over, for a state from before that day."""
    bf = dict(bf or {})
    if bf.get("v") != 2:      # the first version moved on without reading most headlines: start over
        bf = {"v": 2, "i": 0, "seen": 0, "inWindow": 0, "kept": 0, "queue": [],
              "anchor": bf.get("anchor") or (now - timedelta(days=3)).date().isoformat()}
        begun = None
    traded = {s["id"]: s for s in stocks if s.get("status") == "traded" and s.get("queries")}
    if not bf.get("order"):
        old = begun() if begun and bf["i"] else set(traded)
        if not old & set(traded):
            return bf, []                 # the archive could not be read: which stocks are new is not known yet
        bf["order"] = [sid for sid in traded if sid in old]
    order, weeks = bf["order"], BACKFILL_DAYS // BACKFILL_WINDOW
    late = {sid: dict(x) for sid, x in (bf.get("late") or {}).items() if sid in traded}
    late.update({sid: {"k": 0, "from": (now - timedelta(days=3)).date().isoformat()} for sid in traded if sid not in order and sid not in late})
    bf["late"], total = late, weeks * len(order)
    bf["total"], bf["at"], bf["used"] = total, today, CALLS.get("backfill", 0)     # used: calls taken today
    queue = list(bf.get("queue") or [])
    behind = next((sid for sid, x in late.items() if x["k"] < weeks), None)
    if bf.get("unsupported") or not traded or (bf.get("done") and not queue and not behind):
        return bf, []
    # only what live news leaves unused: the day's reading budget is paced, and weekend statements are what
    # Monday's calls depend on, so old headlines never get ahead of it
    took = CALLS.get("backfill", 0)
    il = now.astimezone(IL)
    spare = classify_allowance(now) - BACKFILL_SPARE - CALLS.get("read", 0) - max(0, took - BACKFILL_DAILY)
    if il.weekday() < 5 and il.hour >= 9:         # a scan reads them before its alerts go out: not while markets trade
        spare = 0
    # ... and a few calls a day of their own in the quiet hours, so the learning from old news keeps moving
    own = BACKFILL_DAILY - took if BACKFILL_HOURS[0] <= il.hour < BACKFILL_HOURS[1] else 0
    grant = max(spare, own)
    newcomer = grant <= 0 and (behind or any(e["stockId"] in late for e in queue)) and CALLS.get("late", 0) < LATE_DAILY
    if newcomer:
        grant = 1
    if not llm_ready() or grant <= 0 or BUDGET["used"] >= MODEL_DAILY_CAP - CALLS_KEPT:
        return bf, []                                 # nobody to read them now: wait, do not skip
    if not queue and not NEWS["paused"]:
        for _ in range(BACKFILL_PER_SCAN):
            behind = next((sid for sid, x in late.items() if x["k"] < weeks), None)
            if behind:
                st, week, start = traded[behind], late[behind]["k"], late[behind]["from"]
                late[behind]["k"] += 1
            elif newcomer:
                break                     # the call was for the new stock alone
            elif bf["i"] >= total:
                bf["done"] = True
                break
            else:
                st, week, start = traded.get(order[bf["i"] % len(order)]), bf["i"] // len(order), bf["anchor"]
                bf["i"] += 1
                if not st:                # taken off the list since
                    continue
            last = datetime.fromisoformat(start) - timedelta(days=week * BACKFILL_WINDOW)
            window = ((last - timedelta(days=BACKFILL_WINDOW - 1)).date().isoformat(), last.date().isoformat())
            match = [m.lower() for m in st.get("match", []) + st.get("leaders", [])]
            qs = st.get("queries", [])
            he = next((q for q in qs if HEB_RE.search(q)), None)
            found, stories = [], set()
            for q in dict.fromkeys([qs[0], he]):
                if not q:
                    continue
                for item in safe(fetch_news, q, "he" if HEB_RE.search(q) else "en", window, default=[]) or []:
                    title = item["title"]
                    bf["seen"] += 1
                    if not title or not (window[0] <= item["at"].date().isoformat() <= window[1]):
                        continue
                    bf["inWindow"] += 1
                    if match and not names_it(title, match, st.get("display")):
                        continue
                    rule = match_rule(title, COMPANY_RULES, match, st.get("leaders", []))
                    negated = bool(rule) and any(n in title.lower() for n in NEGATIONS) and rule["type"] not in ("management", "delay")
                    eid = hashlib.sha1((st["id"] + re.sub(r"\W+", "", title.lower())[:60]).encode()).hexdigest()[:16]
                    found.append({"id": eid, "stockId": st["id"], "at": iso(item["at"]), "type": "news", "q": q, "via": "backfill",
                                  "foundAt": iso(now), "rule": rule["type"] if rule else "other", "label": rule["label"] if rule else "",
                                  "classifiedBy": "rules", "norule": rule is None, "title": title, "summary": "",
                                  "impact": impact_word(0), "dir": 0 if (negated or not rule) else rule["dir"],
                                  "weight": rule["weight"] if rule else 1, "quality": source_quality(item["source"]),
                                  "important": False, "source": item["source"], "url": ""})
            # one headline a story (the same few leading words on the same day), the best sources first
            found.sort(key=lambda e: (e["norule"], -e["quality"]))
            for e in found:
                key = (e["at"][:10], " ".join(sorted(words(e["title"]))[:4]))
                if key not in stories and len(stories) < BACKFILL_KEEP:
                    stories.add(key)
                    queue.append(e)
        # the search must really return the asked dates; if it mostly does not, stop instead of filing live news as old
        if bf["seen"] >= 40 and bf["inWindow"] < 0.5 * bf["seen"]:
            bf.update(done=True, unsupported=True, queue=[])
            return bf, []
    chunk, rest = queue[:CLASSIFY_BATCH * CLASSIFY_MAX_CALLS], queue[CLASSIFY_BATCH * CLASSIFY_MAX_CALLS:]
    kept = refine_with_model(chunk, stocks_by_id, grant) if chunk else []
    if newcomer:
        n = CALLS.get("backfill", 0) - took
        CALLS["backfill"], CALLS["late"] = took, CALLS.get("late", 0) + n
    bf["used"] = CALLS.get("backfill", 0)
    read = [e for e in kept if e.get("classifiedBy") == "model"]
    unread = [e for e in chunk if e.get("classifiedBy") != "model"]        # the model stopped early: they wait
    for e in read:
        for k in ("titleHe", "effect", "summary", "norule", "relevant"):  # the archive needs the grading, not the prose
            e.pop(k, None)
    bf["queue"] = unread + rest
    bf["kept"] += len(read)
    return bf, read


def earnings_rule(study):
    """The finding about sessions that react to results, when the filing study supports it: enough cases,
    and staying in range clearly rarer than on an ordinary day. Returns the measured numbers or None."""
    f = (study or {}).get("filings") or {}
    e, o = (f.get("kinds") or {}).get("earnings"), f.get("ordinary")
    return e if e and o and e["n"] >= 40 and e["flatHigh"] < 0.5 * o["flat"] else None


FILING_RULE_MIN = 30      # judged cases of a kind of filing before it may make a call
FILING_WORDS = {"agreement": "הסכם מהותי (סעיף 1.01 בדיווח 8-K)", "offering": "תשקיף להנפקת מניות",
                "management": "שינוי בהנהלה", "other8k": "דיווח 8-K אחר", "report": "דוח רבעוני או שנתי"}


def filing_rules(study):
    """The kinds of US filing whose session-after direction beat the live habit on years of filings: enough
    cases, the 90% interval of the gain above zero, and still a gain with any one company left out. Results
    filings have their own rule. Re-measured every night, so a kind joins or leaves as the cases add up."""
    kinds = ((study or {}).get("filings") or {}).get("kinds") or {}
    return {k: v for k, v in kinds.items() if k != "earnings" and v.get("lean") and v.get("judged", 0) >= FILING_RULE_MIN
            and v.get("gainLow", -1) > 0 and (v.get("gainDropOne") or -1) > 0}


def fresh_filing(events, sid, now, rules):
    """A filing of a measured kind that this stock made since the last session, or None."""
    for e in events:
        if e["stockId"] != sid or not (e.get("source") or "").startswith("SEC ") \
                or not 0 <= (now - parse_iso(e["at"])).total_seconds() < 20 * 3600:
            continue
        form = e["source"][4:]
        items = (e.get("title") or "").split("items ")[-1] if form == "8-K" else ""
        kind = fmodel.filing_kind(form, items)
        if kind in rules:
            return dict(rules[kind], kind=kind)
    return None


MEMORY_HOURS = 36         # a story this recent still has its session ahead


def memory_for(events, sid, now, memory):
    """What similar past news did to this stock, for its latest story that the memory knows: the stock's
    own earlier stories of the same kind and direction, or the same kind across all the stocks."""
    best = None
    for e in events:
        if e.get("stockId") != sid or not e.get("at") or not 0 <= (now - parse_iso(e["at"])).total_seconds() < MEMORY_HOURS * 3600:
            continue
        got = research.memory_lookup(memory, sid, e)
        if got and (not best or e["at"] > best[0]["at"]):
            best = (e, got)
    if not best:
        return None
    e, g = best
    n5 = g.get("n5") or 0
    return {"title": clip(e.get("title") or "", 160), "at": e["at"], "kind": e.get("label") or e.get("rule"), "dir": e.get("dir") or 0,
            "scope": g["scope"], "n": g["n"], "up": round(100 * g["up"] / g["n"]), "down": round(100 * g["down"] / g["n"]),
            "flat": round(100 * g["flat"] / g["n"]), "avg1": round(g["sum1"] / g["n"], 2), "call": g["call"],
            "rate": round(100 * g[g["call"]] / g["n"]), "n5": n5,
            "up5": round(100 * g["up5"] / n5) if n5 else None, "down5": round(100 * g["down5"] / n5) if n5 else None,
            "avg5": round(g["sum5"] / n5, 2) if n5 else None, "examples": g.get("examples") or []}


def memory_call(fc, mem, test):
    """The memory makes the official call only after it has beaten the habit going forward in time, with the
    low end of its range above zero, over enough sessions. Until then it is shown, not followed."""
    if not mem or not (test or {}).get("promoted") or fc.get("basis") != "base":
        return fc
    word = {"up": "עלייה", "down": "ירידה", "flat": "ללא כיוון"}[mem["call"]]
    conf = max(40, min(65, mem["rate"]))
    return dict(fc, dir=mem["call"], basis="memory", confidence=conf, strong=False, week=round(week_confidence(mem["call"], "memory", conf)),
                reason=(fc.get("reason", "") + f" לפי {mem['n']} ידיעות דומות מהעבר, ביום שאחריהן: {word} ב-{mem['rate']}% "
                        f"מהמקרים. הזיכרון הזה עבר את ההרגל של המניה במבחן לאורך זמן.").strip())


def reacting_to_results(events, sid, now):
    """Has this company filed its results (8-K item 2.02) since the last session? Then the coming session is
    the one that reacts to them."""
    return any(e["stockId"] == sid and e.get("source") == "SEC 8-K" and "2.02" in (e.get("title") or "")
               and 0 <= (now - parse_iso(e["at"])).total_seconds() < 20 * 3600 for e in events)


STUDY_HOUR = 4            # Israel time: by then last night's New York bars are in


def year_ranges(bars, tickers, today):
    """{ticker: [low, high]} of the last 365 days for the Tel Aviv stocks, in shekels, from the bars kept here. Yahoo's own 52-week
    range mixes shekels and agorot where a stock's quotes changed unit within the year: on Jan 2 2027 Next Vision's low
    stood at 2.17 (it was 152) and its high at 314.8 (it was 407), so the page and the analysis had it a third below its
    high, and not half."""
    first, out = (datetime.fromisoformat(today) - timedelta(days=365)).date().isoformat(), {}
    for t in tickers:
        b = (bars.get("t") or {}).get(t) or {}
        rows = [(lo, hi) for d, lo, hi in zip(b.get("d") or [], b.get("l") or [], b.get("h") or []) if d > first and lo > 0]
        if t.endswith(".TA") and len(rows) >= 150:
            out[t] = [round(min(lo for lo, _ in rows) / 100, 2), round(max(hi for _, hi in rows) / 100, 2)]
    return out


def study_step(prev, res_info, stocks, today, hour):
    """Once a day, grade the forecasting model walk-forward on all the collected bars and keep the grades for
    the site and the nightly report. The fitted model itself goes to the research branch."""
    if not res_info or res_info.get("tickers", 0) < 0.9 * max(1, res_info.get("wanted", 1)):
        return None                                   # the bars are still being collected
    if (prev and (prev.get("trainedOn") == today or hour < STUDY_HOUR) and prev.get("tickers") == res_info.get("tickers")
            and "filings" in prev and "dual" in prev and "rates" in prev and "ranges" in prev and "reach" in prev and "week" in (prev["reach"] or {"week": 0}) and "now" in prev and prev.get("resV") == RES_V and (prev.get("outside") is not None or not OUT_LIVE)):
        return None
    bars = research.load(research.BARS, None)
    if not bars:
        return None
    m = fmodel.train(bars, {s["ticker"]: s.get("category") for s in stocks if s.get("ticker")}, today)
    if not m:
        return None
    research.save(research.MODEL, m)
    sec = (research.load(research.ARCHIVE, {}) or {}).get("sec")
    filings = safe(fmodel.filing_study, bars, sec)
    reacts = safe(fmodel.results_sessions, bars, sec) or {}
    early = (safe(fmodel.outside_study, bars, research.load(research.HOURS, None), 17, reacts) or {}) if OUT_LIVE else None     # {}: tried, not again today
    reach = safe(ranges.study, bars, reacts) or {}
    if reach:
        reach["results"] = safe(results_hours, sec) or {}
    return {"reach": reach, "ranges": safe(year_ranges, bars, [s["ticker"] for s in stocks if s.get("ticker")], today) or {}, "filings": filings, "dual": safe(fmodel.dual_study, bars), "rates": safe(fmodel.rate_study, bars) or {}, "results": safe(filing_dates, sec) or {}, "resV": RES_V, "outside": early, "trainedOn": today, "tickers": res_info.get("tickers"), "stockDays": m["stockDays"], "stocks": m["stocks"],
            "firstBar": res_info.get("firstBar"), "grades": m["grades"],
            "promoted": sorted(k for k, f in m["fits"].items() if f["promote"]),
            "now": safe(nowcast.study, research.load(research.session_path(), {}), bars.get("t", bars), reacts) or {}}


def run(now=None):
    now = now or datetime.now(timezone.utc)
    CLOCK.update(start=time.monotonic(), model=0.0)
    net.start()
    watch = load_json(WATCH, {"stocks": []})
    state = load_json(DATA, {})
    state.update(load_json(STATE, {}))       # bookkeeping lives in its own file (older runs kept it in data.json)
    state["gaps"] = safe(checkup.gap, state.get("gaps"), (state.get("meta") or {}).get("lastRun"), iso(now), default=state.get("gaps") or [])
    analysis = load_json(ANALYSIS, {})
    TG["chat"], TG["claimed"] = state.get("tgChat"), False
    if handle_commands(watch, state):
        WATCH.write_text(json.dumps(watch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stored = state.get("updates", [])
    if state.get("clockV") != CLOCK_V:
        safe(mend_times, stored, state)
    events, shown = [e for e in stored if not e.get("shown")], [e for e in stored if e.get("shown")]      # see still_shown
    # stored headlines must still pass today's rules (the rules get stricter over time)
    events = [e for e in events if e.get("classifiedBy") != "rules"
              or (e["stockId"] == "macro" and match_rule(e["title"], MACRO_RULES))
              or (e["stockId"] != "macro" and (e.get("rule") != "other" or e.get("quality", 0) >= 0.9))]
    by_id = {s["id"]: s for s in watch["stocks"]}
    for e in events:          # keyword-sorted headlines are re-read with today's (stricter) rules
        st = by_id.get(e["stockId"])
        if e.get("classifiedBy") != "rules" or not st:
            continue
        m = [x.lower() for x in st.get("match", []) + st.get("leaders", [])]
        r = match_rule(e["title"], COMPANY_RULES, m, st.get("leaders", []))
        neg = bool(r) and any(n in e["title"].lower() for n in NEGATIONS) and r["type"] not in ("management", "delay")
        d = 0 if (not r or neg) else r["dir"]
        e.update(rule=r["type"] if r else "other", label=r["label"] if r else "", dir=d, impact=impact_word(d),
                 summary=(NEGATED_HE if neg else why_for(r)) if r else "",
                 type=r["type"] if r and r["type"] in ("analyst", "statement") else "news")
        if not r:
            e["important"] = False
    for e in events:
        if e["stockId"] == "macro" and e.get("classifiedBy") == "rules":
            e["summary"] = why_for(match_rule(e["title"], MACRO_RULES))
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
    earn_rule = earnings_rule(state.get("study"))
    file_rules = filing_rules(state.get("study"))
    ny_rules, out_rules = dual_rules(state.get("study")), early_rules(state.get("study")) if OUT_LIVE else {}
    trust_record = news_record(state.get("forecasts", []))
    trust = news_trust(state.get("forecasts", []))
    hist = []
    prev = {s["id"]: s for s in state.get("stocks", [])}
    alerted = state.get("alerted", {})
    seen = state.get("seen", [])
    known = {e["id"] for e in stored} | set(seen)
    today_il = now.astimezone(IL).date().isoformat()
    hour_il = now.astimezone(IL).hour
    BUDGET["used"] = (state.get("modelCalls") or {}).get(today_il, 0)
    TAUGHT["he"] = amend.taught(state.get("marks"), now)
    CALLS.clear()
    MENDED.clear()
    if (state.get("calls") or {}).get("day") == today_il:
        CALLS.update({k: int(v) for k, v in state["calls"].items() if k in ("read", "backfill", "judge", "record", "slips", "mend", "late", "war")})
    use_days = dict(state.get("modelUse") or {})
    USE.clear()
    USE.update({m: list(v) for m, v in (use_days.get(today_il) or {}).items()})
    LIMITS.clear()
    LIMITS.update(state.get("modelLimits") or {})
    OUTAGE["on"] = False
    BUSY.clear()
    SILENT.clear()
    SILENT.update(still_silent(state.get("silent"), now))
    BUSY.update(SILENT)
    LLM.clear()
    if (state.get("llm") or {}).get("day") == quota_day(now):
        if state["llm"].get("v") == 2:        # model lists chosen by an older version are chosen again
            LLM.update({k: v for k, v in state["llm"].items()
                        if k not in ("day", "badKey", "exhausted") and v not in ([], None)})
    LLM["v"] = 2
    REACT.clear()
    REACT.update(state.get("reactions") or {})
    if REACT.get("v") != 2:      # the old tallies mixed news without a direction into the hit rate: count again
        REACT.clear()
        REACT["v"] = 2
        for e in events:
            e.pop("react", None)
    ADJ.clear()
    ADJ.update(state.get("adjust") or {})
    ADJ_VOTES.clear()
    ADJ_VOTES.update(state.get("adjustVotes") or {})
    REACT_ARCH.clear()
    arch_news = ((state.get("research") or {}).get("news")) or {}
    if arch_news.get("followDays", 0) >= NEWS_MIN_DAYS:
        REACT_ARCH.update(arch_news.get("byTypeC") or {})
    if state.get("adjV") != 2:   # weights that were moved by a single miss each go back; the miss stays as one vote
        for sid, kinds_ in ADJ.items():
            for kind, v in kinds_.items():
                ADJ_VOTES[f"{sid}|{kind}"] = 1 if v > 1 else -1
        ADJ.clear()
    CALIB.clear()
    CALIB.update(calibration(state.get("forecasts", [])))
    RATES.clear()
    RATES.update((state.get("study") or {}).get("rates") or {})
    scan_n = int(state.get("scanN", 0)) + 1
    full = scan_n % 3 == 1                       # the wider set of searches runs every third scan
    NEWS.update(fail=0, ok=0, paused=bool(state.get("newsPauseUntil")) and now < parse_iso(state["newsPauseUntil"]))
    bench = state.get("bench") or {}
    if full or not bench:                        # market indexes, to tell a stock's own move from the market's
        for sym in set(BENCH.values()):
            got = safe(fetch_prices, sym)
            if got and got[0]:
                bench[sym] = {aware(t).date().isoformat(): round(c, 4) for t, c in got[0]}
    market_mom = {}
    for suffix, sym in BENCH.items():
        series = [v for _, v in sorted((bench.get(sym) or {}).items())]
        if len(series) >= 6:
            market_mom[suffix] = round((series[-1] / series[-6] - 1) * 100, 2)
    fund = {k: tidy_facts(v) if isinstance(v, dict) else v for k, v in (state.get("fund") or {}).items()}
    watch_changed = False
    CAPS.clear()
    READ_IDS.clear()
    told_log = state.get("toldLog")
    if told_log is None:                         # the first scan that keeps this log: from the stored headlines
        told_log, once = [], set(state.get("toldStories") or [])
        for e in sorted(events, key=lambda e: e.get("foundAt") or e["at"]):
            if e.get("important") and e.get("story") in once:
                once.discard(e["story"])
                notify.remember(told_log, e, e.get("foundAt") or e["at"])
    TOLD.clear()
    TOLD.update(notify.told_titles(amend.standing(told_log), now))
    CAPS.update({k: (v["marketCap"], "₪" if str(v.get("currency", "")).upper() in ("ILS", "ILA") else "$")
                 for k, v in fund.items() if isinstance(v, dict) and v.get("marketCap")})
    CAPS["fx"] = state.get("fx") or 3.5              # shekels per dollar, for a sum named in the other currency
    fund_budget = 4                              # company facts are refreshed once a day, a few per scan
    for st in watch["stocks"]:
        cat = category_of(fund.get(st["id"])) if st.get("category") in (None, "", "other") else None
        if cat:
            st["category"], watch_changed = cat, True
    hist_by_id = {}
    seen_bars = dict(state.get("bars") or {})    # the latest daily bars each scan saw, to fill holes in the feed
    known_divs = dict(state.get("divs") or {})   # per stock: its dividends, {ex-dividend day: amount}
    div_log = dict(state.get("divLog") or {})    # per stock: the dividend days the owner was told about
    EXDIV.clear()
    quotes = {}                                  # latest price and its time per stock, for the paper portfolio
    fx, dual = state.get("fx"), dict(state.get("dual") or {})
    if full or not fx:                           # shekels per dollar, for the paper portfolio
        got = safe(fetch_prices, "ILS=X")
        if got and got[0]:
            fx = round(got[0][-1][1], 4)
            for t, u in fmodel.DUAL.items():     # the same company's closes in New York, for a stock listed in both
                away = safe(fetch_prices, u) if any(s.get("ticker") == t for s in watch["stocks"]) else None
                if away and away[0]:
                    old = dual.get(t) or {}
                    dual[t] = {"away": kept_book(away, old.get("away")), "fx": kept_book(got, old.get("fx"), intraday=False), "got": iso(now)}
    outs, out_log = dict(state.get("outside") or {}), dict(state.get("outsideLog") or {})
    ny_now, early_moves = outside.phase(now), []  # New York outside regular hours: prices, and sharp moves of this scan
    open_day, open_calls = preopen.due(now, state.get("preopen")) if out_rules else "", {}     # the last minutes before New York opens
    future = state.get("future") or {}            # the index future since New York closed: {"after": that day, "pc", "t"}
    if (full or open_day) and ny_now != "day":
        got_f, day_f = safe(fetch_outside, fmodel.OUT_FUTURE), outside.last_session(now)
        moved = safe(outside.since_close, got_f, day_f, now) if got_f else None
        if moved is not None:
            future = {"after": day_f, "t": iso(now), **dict(zip(("pc", "p0", "p"), moved))}     # p0: the price at that close
    alerts, new_events, stocks_out, prices = [], [], [], {}
    heavy = {}                                   # how weighty each alert is, for the order of the morning message
    sharp, found_why = [], []                    # sharp moves of this scan; reasons found now for earlier ones
    sharp_log = state.get("sharp") or {}         # per stock: the move last reported on its latest session
    first_run = not state.get("seen")

    open_moves = {u["stockId"]: u for u in unexplained
                  if not u.get("explainedBy") and (now - parse_iso(u["at"])) < timedelta(hours=48)}
    SEARCH.update(engines={}, queries={}, until=time.monotonic() + NEWS_SECONDS, cut=None)
    qstats = state.get("qstats") or {}
    ai_terms = state.get("aiSearch") or {}
    new_events += collect_events(dict(watch.get("macro", {}), id="macro"), known, now, full)
    k = next((i for i, st in enumerate(watch["stocks"]) if st["id"] == state.get("newsFrom")), 0)
    for st in watch["stocks"][k:] + watch["stocks"][:k]:
        extra = list(learned.get(st["id"], []))
        mv = open_moves.get(st["id"])
        if mv:   # still looking for the reason behind a sharp move: search harder for this stock
            en, word = st.get("nameEn") or st["name"], "falls" if mv["changePct"] < 0 else "jumps"
            extra += [f"{en} stock {word}", f"{en} shares why", f"מניית {st['name']}"]
        # focus stocks (the owner's main ones) get the wide search, Bing and Yahoo on every scan, not every third
        new_events += collect_events(st, known, now, full or bool(mv) or bool(st.get("focus")), extra,
                                     ai_terms.get(st["id"]), qstats, scan_n, full or bool(mv))
    state["newsFrom"] = SEARCH["cut"] if SEARCH["cut"] != "macro" else None      # where the next scan begins
    more_status = (state.get("more") or {}).get("status") or {}
    # the feeds read whole and the sources that need a key (Finnhub, X). Until Jan 2 2027 on every third scan: a paper's headline then
    # waited up to 15 minutes by day and 45 by night, and the searches mostly had it first
    got_more = safe(extra_sources, watch["stocks"], known, now, state.get("more"), today_il, hour_il, None, dict(watch.get("macro", {}), id="macro"), full)
    if got_more:
        new_events += got_more[0]
        seen = seen + got_more[1]
        state["more"], more_status = got_more[2], got_more[3]
    for k, (runs, hits) in SEARCH["queries"].items():          # each phrase's record: runs, finds
        rec = qstats.setdefault(k, [0, 0])
        rec[0] += runs
        rec[1] += hits
    eng = state.get("engines") or {}
    day_e = eng.setdefault(today_il, {})
    for k, v in SEARCH["engines"].items():
        d0 = day_e.setdefault(k, {"items": 0, "new": 0})
        d0["items"] += v["items"]
        d0["new"] += v["new"]
    for d0 in sorted(eng)[:-8]:
        eng.pop(d0)
    state["engines"] = eng
    if full and llm_ready():           # every 3 days, the model suggests search phrases and names for a few stocks
        due = [st for st in watch["stocks"] if (ai_terms.get(st["id"]) or {}).get("day", "") <
               (now - timedelta(days=3)).astimezone(IL).date().isoformat()][:2]
        if sum((t or {}).get("day") == today_il for t in ai_terms.values()) >= SUGGEST_DAILY:
            due = []
        for st in due:
            recent = [e.get("titleHe") or e["title"] for e in events if e["stockId"] == st["id"]][:8]
            got = ai_search_terms(st, recent)
            if got:
                ai_terms[st["id"]] = dict(got, day=today_il)
    seen = (seen + [e["id"] for e in new_events])[-SEEN_KEEP:]   # remember rejected headlines too
    stocks_by_id = {s["id"]: s for s in watch["stocks"]}
    unread = {e["id"] for e in new_events if e.get("via") in SOURCE_NAMES}
    # new headlines are read together with the ones still waiting for a call; the day's count of what the
    # reader got to is kept: headlines read, and headlines given up after waiting a day
    new_events, state["waiting"], rd = read_with_queue(new_events, state.get("waiting"), stocks_by_id, now, unread, events)
    for key, name in (("readN", "read"), ("keptN", "kept"), ("lostN", "lost"), ("lostRepN", "lostRep")):
        LLM[key] = LLM.get(key, 0) + rd[name]
    # a headline from a feed read whole that the model did not get to (budget, outage) is not kept on a name
    # match alone, and is not forgotten either: the next scan brings it again. One that waits in the queue does not
    unread -= {e["id"] for e in new_events} | {e["id"] for e in state["waiting"]}
    unread = {i for i in unread if i not in READ_IDS}
    if unread:
        seen = [i for i in seen if i not in unread]
    # headlines stored on a keyword (the model was away, or they rang on it) are re-read by it, a batch per scan,
    # so their translation and explanation come from the model too. Copies of a story already read are not
    if llm_ready() and full and not LLM.get("exhausted") and not LLM.get("badKey"):
        old = [e for e in events if e.get("classifiedBy") == "rules" and not e.get("copy") and (now - parse_iso(e["at"])) < timedelta(days=3)]
        batch = sorted(old, key=lambda e: e["at"], reverse=True)[:CLASSIFY_BATCH]
        if batch and (len(batch) >= 4 or any(now - parse_iso(e.get("foundAt") or e["at"]) >= timedelta(hours=1) for e in batch)):
            keep = {e["id"] for e in refine_with_model(batch, stocks_by_id)}
            done = {e["id"] for e in batch if e.get("classifiedBy") == "model"}
            events = [e for e in events if e["id"] not in done or e["id"] in keep]
    SOURCES.clear()
    FILED.clear()
    traded = [st for st in watch["stocks"] if st.get("status") == "traded" and st.get("ticker")]
    us = [st for st in traded if "." not in st["ticker"]]
    sources_state = state.get("sources") or {}
    if full:
        cik = state.get("cik") or {}
        if cik.get("_day") != today_il or any(st["ticker"] not in cik for st in us):       # or a stock was added today
            got = safe(sec_ciks)
            if got:
                cik = {st["ticker"]: got.get(st["ticker"].upper()) for st in us}
                cik["_day"] = today_il
        ok = 0
        for st in us:
            if cik.get(st["ticker"]):
                found = safe(sec_events, st, cik[st["ticker"]], known, now)
                if found is not None:
                    ok += 1
                    new_events += found
        SOURCES["sec"] = "ok" if ok else "error"
        if not ok:
            SOURCES["secError"] = LAST_ERROR.get("sec_events") or LAST_ERROR.get("sec_ciks") or "no company numbers"
        state["cik"] = cik
        maya = safe(fetch_maya, now)
        if maya is None:
            SOURCES.setdefault("maya", "error")
            SOURCES["mayaError"] = LAST_ERROR.get("fetch_maya", "")
        else:
            new_events += maya_events(maya, traded, known, now)
        terms = []
        for st in us:
            terms += [st.get("display") or ""] + [(st.get("nameEn") or "").split()[0]]
        posts = safe(reddit_posts, [t for t in dict.fromkeys(terms) if len(t) >= 2][:20])
        if posts is not None:
            counts = reddit_counts(posts, us)
            rd = state.get("reddit") or {}
            for sid, c in counts.items():
                h = rd.setdefault(sid, {})
                days = h.setdefault("days", {})
                days[today_il] = max(days.get(today_il, 0), c["count"])
                for d0 in sorted(days)[:-14]:
                    days.pop(d0)
                past = [v for d0, v in days.items() if d0 != today_il]
                base = sum(past) / len(past) if len(past) >= 3 else None
                h.update(now=c, base=round(base, 1) if base is not None else None)
                eid = hashlib.sha1(f"{sid}reddit{today_il}".encode()).hexdigest()[:16]
                if base is not None and c["count"] >= max(8, 3 * base) and eid not in known:
                    known.add(eid)
                    lean = (c["bull"] - c["bear"]) / max(1, c["bull"] + c["bear"])
                    d = 1 if lean >= 0.3 else -1 if lean <= -0.3 else 0
                    st = stocks_by_id[sid]
                    w = 3 if c["count"] >= 6 * max(1, base) else 2
                    word = {1: "רוב הפוסטים אופטימיים", -1: "רוב הפוסטים פסימיים", 0: "הטון מעורב"}[d]
                    new_events.append(make_event(sid, eid, iso(now), "social", "קפיצה באזכורים ברדיט", d, w,
                                                 f"Reddit mentions of {st.get('display')} jump to {c['count']} a day (usual {base:.0f})",
                                                 f"קפיצה באזכורים של {st['name']} ברדיט: {c['count']} פוסטים ביממה, בדרך כלל {base:.0f}. {word}.",
                                                 "https://www.reddit.com/search/?q=" + quote_plus(st.get("display") or st["name"]),
                                                 "Reddit", etype="social", important=w >= 3))
            state["reddit"] = rd
        sources_state = dict(SOURCES, at=iso(now), more=more_status, names=SOURCE_NAMES)
    else:                                                         # the papers are read on every scan, the rest above on the wide ones
        sources_state = dict(sources_state, more=dict(sources_state.get("more") or {}, **more_status), names=SOURCE_NAMES)
    halts_was = (sources_state.get("more") or {}).get("halts") or {}
    if full or (ny_now and halts_was.get("s") == "ok"):             # every scan while New York trades, as long as it answers
        try:
            rows_h = fetch_halts()
            how_h = {"s": "ok", "items": len(rows_h)}
        except Exception as exc:
            rows_h, how_h = [], {"s": "error", "why": str(exc) if isinstance(exc, sources.SourceError) else type(exc).__name__}
        said_h, state["halts"] = safe(halt_alerts, rows_h, state.get("halts"), watch["stocks"], now) or ([], state.get("halts") or {})
        for text in said_h:
            heavy[text] = 5
            alerts.append(text)
        sources_state = dict(sources_state, more=dict(sources_state.get("more") or {}, halts=dict(how_h, new=len(said_h))))
    reddit_now = {sid: dict(h.get("now") or {}, base=h.get("base")) for sid, h in (state.get("reddit") or {}).items()}
    filed_at = {}
    for sid in {*(state.get("filedAt") or {}), *FILED}:
        filed_at[sid] = sorted(x for x in {*((state.get("filedAt") or {}).get(sid) or []), *FILED.get(sid, ())} if now - parse_iso(x) < timedelta(days=KEEP_DAYS_LONG + 7))
    state["filedAt"] = filed_at
    results_on = {}
    for sid, x in prev.items():
        try:
            results_on[sid] = parse_iso((x.get("fund") or {}).get("earnings") + "T21:00:00Z")
        except (TypeError, ValueError):
            pass
    filed_dates, shelf = (state.get("study") or {}).get("results") or {}, []
    kept_rows = lambda: shelf or shelf.extend((research.load(research.ARCHIVE, {}) or {}).get("events") or []) or shelf      # read once a scan, and only when asked
    safe(mark_redated, new_events, kept_rows)
    safe(mark_retold, new_events if state.get("retoldV") == RETOLD_V else events + new_events, kept_rows, stocks_by_id, filed_dates, events)
    safe(mark_lone, new_events, kept_rows, stocks_by_id)
    if any(found_after(e) >= LATE_HOURS for e in new_events):
        safe(mark_undated, [*{e["id"]: e for e in [*kept_rows(), *events, *new_events]}.values()], now)
    mark_old_news(events + new_events, stocks_by_id, filed_dates, filed_at, results_on)
    in_memory = events
    if state.get("roomV") != ROOM_V and state.get("clockV"):       # a list that the old ceiling has cut, not one that only begins
        events = events + (safe(bring_back, events + new_events, kept_rows(), stocks_by_id, now) or [])
    events = retain_events(events + new_events, now)
    shown = still_shown(in_memory + shown, events, state.get("toldLog"), now)
    names = {s["id"]: s["name"] for s in watch["stocks"]}

    # How late did the search find each headline? Until Dec 22 the gap ran to the moment the headline was kept,
    # so the hours a headline waited for its reading were blamed on the search (3 of 20 lessons checked), every
    # late copy of a story the bot already held counted as a late find (6 of 17), and 59 of the 80 lessons
    # shown were this one lesson, each saying a source "is now scanned" when nothing had changed.
    lags = state.get("lags") or []
    late_today = {x.get("stockId") for x in lessons if x["id"].startswith("l-late-") and x["at"][:10] == iso(now)[:10]}
    for e in new_events:
        if e.get("via") and e["stockId"] != "macro":
            h = (parse_iso(e.get("foundAt") or iso(now)) - parse_iso(e["at"])).total_seconds() / 3600
            if 0 <= h <= 72:
                lags.append({"h": round(h, 1), "via": e["via"], "imp": bool(e.get("important")), "at": iso(now)})
            st = stocks_by_id.get(e["stockId"])
            if e.get("important") and h >= 4 and st and not first_run and st["id"] not in late_today \
                    and not told_before(e, events, stocks_by_id):
                late_today.add(st["id"])            # one such lesson a day for a stock: the rest are in the gap figures
                q = e.get("q", "")
                promoted = e["via"] == "google" and q and q != (st.get("queries") or [""])[0] \
                    and q not in learned.get(st["id"], [])
                if promoted:
                    learned[st["id"]] = (learned.get(st["id"], []) + [q])[-3:]
                eng_he = dict({"google": "Google News", "bing": "Bing News", "yahoo": "Yahoo Finance"}, **SOURCE_NAMES).get(e["via"], e["via"])
                add_lesson(lessons, f"l-late-{e['id']}", now, f"ידיעה חשובה על {st['name']} נמצאה באיחור של {round(h)} שעות",
                           f"\"{e.get('titleHe') or e['title']}\" פורסמה ב-{e.get('source', '')} ונמצאה דרך {eng_he}"
                           + (f" בחיפוש \"{q}\"." if q and e["via"] != "yahoo" else "."),
                           (f"החיפוש \"{q}\" נכנס לסריקה הקבועה (כל 5 דקות)." if promoted else
                            "לא נמצא חיפוש חדש להוסיף. האיחור נרשם בלוח \"מנוע החיפוש\"."),
                           st["id"], sig=3 if h >= 12 else 2, cat="search")
    state["lags"] = lags[-300:]

    # a reason found late for a sharp move becomes a lesson, and the search that found it becomes permanent
    for e in new_events:
        mv = open_moves.get(e["stockId"])
        if mv and not mv.get("explainedBy") and explains(e, mv):
            for u in unexplained:              # every open record of this stock's move, so it is explained once
                if u["stockId"] == e["stockId"] and not u.get("explainedBy") \
                        and (now - parse_iso(u["at"])) < timedelta(hours=48):
                    u["explainedBy"] = e["title"]
            hours = round((now - parse_iso(mv["at"])).total_seconds() / 3600)
            st = stocks_by_id[e["stockId"]]
            if not st.get("muted"):
                found_why.append((e, mv))
            q = e.get("q") or ""
            added = bool(q) and q not in st.get("queries", []) and q not in learned.get(st["id"], [])
            if added:
                learned[st["id"]] = (learned.get(st["id"], []) + [q])[-3:]
            lessons.insert(0, {"id": "l-" + mv["id"], "at": iso(now), "stockId": st["id"], "sig": 3 if abs(mv["changePct"]) >= 5 else 2,
                               "cat": "search",
                               "title": (f"תנועה של {pct(mv['changePct'])} שהוסברה באיחור של כ-{hours} שעות" if hours >= 1 else
                                         f"הסיבה לתנועה של {pct(mv['changePct'])} נמצאה בחיפוש המורחב"),     # not "late by about 0 hours"
                               "what": f"הסיבה שנמצאה: {e['title']}",
                               "fix": (f"החיפוש \"{q}\" נוסף לסריקה הקבועה של המניה." if added else
                                       f"החיפוש \"{q}\" כבר בסריקה הקבועה, ולכן לא השתנה דבר." if q else
                                       "הידיעה הגיעה ממקור שנקרא במלואו ולא מחיפוש, ולכן לא השתנה דבר בחיפוש."),
                               "auto": True})

    for st in watch["stocks"]:
        ny = since = ahead = None
        out = {k: st[k] for k in ("id", "name", "category", "status", "focus") if k in st}
        out.update(nameEn=st.get("nameEn", ""), ticker=st.get("display", ""), exchange=st.get("exchange", ""),
                   currency=st.get("currency", ""), statusNote=st.get("statusNote", ""), updatedAt=iso(now))
        if st.get("muted"):
            out["muted"] = True
        if st.get("alerts"):
            out["alerts"] = st["alerts"]
        change = momentum = sentiment = habit_rates = None
        if st.get("status") == "traded" and st.get("ticker"):
            got = safe(fetch_prices, st["ticker"])
            if got and len(got[0]) >= 2:
                closes, cur = got[0], got[1]
                intraday = got[2] if len(got) > 2 else []
                volumes = got[3] if len(got) > 3 else []
                div = 100.0 if (cur in ("ILA", "ILa") or (cur is None and st["ticker"].endswith(".TA"))) else 1.0
                closes = [(aware(t), c / div) for t, c in closes]
                intraday = [(aware(t), c) for t, c in intraday]
                closes = safe(merge_bars, closes, [(t, c / div) for t, c in intraday], seen_bars.get(st["id"]),
                              default=closes)
                seen_bars[st["id"]] = {t.date().isoformat(): round(c, 4) for t, c in closes[-15:]}
                # Every figure below but the chart and the price itself is read from closes without the dividends: on its
                # ex-dividend day a stock opens lower by the dividend, and that is no fall (see dividends.py)
                raw, last_bar = safe(dividends.same_unit, closes, default=closes), closes[-1][0].date().isoformat()
                mine_d = safe(dividends.merge, known_divs.get(st["id"]), {d: a / div for d, a in (got[4] if len(got) > 4 else {}).items()},
                              today_il, default=known_divs.get(st["id"]) or {})
                if mine_d:
                    known_divs[st["id"]] = mine_d
                coming = (fund.get(st["id"]) or {}).get("div") or {}
                mine_d = dividends.with_announced(mine_d, coming, last_bar)
                closes, exs = safe(dividends.adjust, raw, mine_d, default=(raw, []))
                if exs:
                    EXDIV[st["id"]] = exs
                    out["divs"] = [{"d": x["bar"], "a": round(x["a"], 3), "k": round(x["k"], 5)} for x in exs]
                exday = dividends.on_last_bar(raw, exs) or ({"d": last_bar, "a": None} if coming.get("d") == last_bar else None)
                if exday:
                    out["exDiv"] = exday
                habit_rates = base_rates(closes)
                price = closes[-1][1]
                change = (price / closes[-2][1] - 1) * 100
                if len(closes) >= 6:
                    momentum = (price / closes[-6][1] - 1) * 100
                out.update(price=round(price, 2), changePct=round(change, 2), barDate=closes[-1][0].date().isoformat(),
                           history=[{"t": iso(t), "p": round(c, 2)} for t, c in raw])
                if intraday:
                    out["intraday"] = [{"t": iso(t), "p": round(c / div, 2)} for t, c in intraday[-140:]]
                    out["priceAt"] = iso(intraday[-1][0])
                prices[st["id"]] = (price, closes[-1][0])
                if st["ticker"] in dual:
                    # until today's close is final there is nothing to compare with; the call made before the open stands
                    since = _close_time(closes[-2][0], ".TA") if now < _settled_time(closes[-1][0], ".TA") else None
                    rule = ny_rules.get(st["ticker"]) or {}
                    ny = None if since else safe(fmodel.dual_now, daily_book(raw), dual[st["ticker"]]["away"],
                                                 dual[st["ticker"]]["fx"], rule.get("fit"))
                    if ny:
                        ny.update({k: rule[k] for k in ("used", "usedHit", "usedHabit") if k in rule})
                        out["newYork"] = ny
                side = ".TA" if st["ticker"].endswith(".TA") else ""
                safe(nowcast.grade, state.get("ending"), st["id"], closes, lambda d: now >= _settled_time(datetime.fromisoformat(d).replace(tzinfo=MARKET_CLOSE[side][0]), side))
                if "." not in st["ticker"]:
                    bar = closes[-1][0].date().isoformat()
                    mine = outs.pop(st["id"], None) or {}
                    if mine.get("after") != bar or ny_now == "day":
                        mine = {}                     # the regular price knows better
                    # in the wide scans while it trades there, and once more when the evening is over
                    if (full or open_day) and (ny_now in ("pre", "post") or (not ny_now and not mine.get("end"))):
                        got_o = safe(fetch_outside, st["ticker"])
                        now_o = safe(outside.latest, got_o, bar, price, now) if got_o else None
                        if now_o:
                            mine = dict(now_o, t=iso(now_o["t"]))
                        if got_o and not ny_now:
                            mine = dict(mine, after=bar, end=True)
                    if mine:
                        outs[st["id"]] = mine
                    firsts = {}
                    for t, c in intraday:
                        z = t.astimezone(preopen.NY)
                        if z.hour * 60 + z.minute >= 570:
                            firsts.setdefault(z.date().isoformat(), c)
                    safe(preopen.grade, state.get("preopen"), st["id"], closes, firsts,
                         lambda d: now >= _settled_time(datetime.fromisoformat(d).replace(tzinfo=preopen.NY), ""))
                    # a call from it for the coming session; the one made before the open stands until that session's close
                    since = _close_time(closes[-2][0], "") if now < _settled_time(closes[-1][0], "") else None
                    if not since and ny_now != "day" and out_rules:
                        fresh_f = future.get("after") == bar and now - parse_iso(future["t"]) < timedelta(hours=3)
                        ahead = safe(early_call, out_rules, now, closes, mine, future["pc"] if fresh_f else None, st["ticker"])
                    if mine.get("p"):
                        out["outside"] = {k: mine[k] for k in ("k", "p", "t", "pc")}
                        swing_o = notify.usual_swing(closes + [(now, price)])
                        rec_o = out_log.get(st["id"]) or {}
                        rec_o = rec_o if rec_o.get("after") == bar else {}
                        how_o = notify.outside_word(rec_o.get("c"), mine["held"], swing_o)
                        if how_o and not st.get("muted") and rec_o.get("n", 0) < notify.OUTSIDE_WORDS_MAX:
                            out_log[st["id"]] = {"after": bar, "c": mine["pc"], "n": rec_o.get("n", 0) + 1}    # the figure sent
                            early_moves.append({"st": st, "o": mine, "swing": swing_o, "how": how_o, "last": rec_o.get("c")})
                last_t, last_p = (intraday[-1][0], intraday[-1][1] / div) if intraday else closes[-1]
                quotes[st["id"]] = {"p": round(last_p, 4), "t": iso(last_t),
                                    "cur": "ILS" if st["ticker"].endswith(".TA") else "USD"}
                live = out["intraday"][-1]["p"] if out.get("intraday") else price
                for a in list(st.get("alerts") or []):
                    if (a["side"] == "above" and live >= a["price"]) or (a["side"] == "below" and live <= a["price"]):
                        st["alerts"].remove(a)
                        watch_changed = True
                        word = "עלתה מעל" if a["side"] == "above" else "ירדה מתחת ל"
                        alerts.append(f"🔔 <b>{esc(st['name'])}</b> {word} {num(a['price'])}\nהמחיר עכשיו: {num(live)}")
                hist.append((st, closes))
                hist_by_id[st["id"]] = (st["ticker"], closes)
                if len(volumes) >= 10 and volumes[-1] > 0:
                    avg = sum(volumes[-21:-1]) / len(volumes[-21:-1])
                    if avg > 0:
                        out["volume"] = {"today": int(volumes[-1]), "avg20": int(avg), "ratio": round(volumes[-1] / avg, 2)}
                f0 = fund.get(st["id"]) or {}
                if (f0.get("day") != today_il or f0.get("v") != FUND_V) and full and fund_budget > 0:
                    fund_budget -= 1
                    got_f = safe(fetch_fundamentals, st["ticker"])
                    if got_f:
                        for k in ("hi52", "lo52", "target", "targetHi", "targetLo"):
                            if isinstance(got_f.get(k), (int, float)):
                                got_f[k] = round(got_f[k] / div, 2)
                        f0 = dict(got_f, day=today_il, v=FUND_V)
                        fund[st["id"]] = f0
                year = ((state.get("study") or {}).get("ranges") or {}).get(st["ticker"])
                if year and f0.get("hi52") and f0.get("lo52") and (f0["lo52"] < 0.5 * year[0] or f0["hi52"] < 0.9 * year[1]):
                    f0.update(lo52=year[0], hi52=year[1])      # a break in the source's units: see year_ranges
                if f0:
                    out["fund"] = {k: v for k, v in f0.items() if k not in ("day", "v")}
                if st["id"] in reddit_now and reddit_now[st["id"]].get("count") is not None:
                    out["reddit"] = reddit_now[st["id"]]
            elif st["id"] in prev:   # price source failed: keep the last known numbers
                for k in ("price", "changePct", "barDate", "history", "intraday", "priceAt", "divs", "exDiv"):
                    if k in prev[st["id"]]:
                        out[k] = prev[st["id"]][k]
            if st.get("stocktwits") and full:
                got_s = safe(fetch_sentiment, st["stocktwits"])
                sentiment = got_s if got_s and got_s[0] is not None else None
                if sentiment:
                    out["sentiment"] = {"score": sentiment[0],
                                        "note": f"לפי {sentiment[1]} הודעות מתויגות ב-Stocktwits."}
                if got_s and len(got_s) > 2 and got_s[2]:
                    # a sudden rush of messages about the stock, compared with its usual pace
                    soc = state.setdefault("social", {}).setdefault(st["id"], {})
                    days = soc.setdefault("days", {})
                    days[today_il] = max(days.get(today_il, 0), got_s[2])
                    for d0 in sorted(days)[:-14]:
                        days.pop(d0)
                    past = sorted(v for d0, v in days.items() if d0 != today_il)
                    base = past[len(past) // 2] if len(past) >= 3 else None
                    out["social"] = {"rate": got_s[2], "base": base, "bull": got_s[3], "bear": got_s[4]}
                    eid = hashlib.sha1(f"{st['id']}twits{today_il}".encode()).hexdigest()[:16]
                    if base and got_s[2] >= max(3 * base, 6) and eid not in known:
                        known.add(eid)
                        lean = (got_s[3] - got_s[4]) / max(1, got_s[3] + got_s[4])
                        d = 1 if lean >= 0.3 else -1 if lean <= -0.3 else 0
                        word = {1: "רוב ההודעות אופטימיות", -1: "רוב ההודעות פסימיות", 0: "הטון מעורב"}[d]
                        w = 3 if got_s[2] >= 6 * base else 2
                        ev = make_event(st["id"], eid, iso(now), "social", "קפיצה בדיון ברשתות", d, w,
                                        f"Stocktwits activity on {st['stocktwits']} jumps to {got_s[2]:.0f} messages an hour (usual {base:.0f})",
                                        f"קפיצה בדיון על {st['name']} ב-Stocktwits: {got_s[2]:.0f} הודעות בשעה, בדרך כלל {base:.0f}. {word}.",
                                        f"https://stocktwits.com/symbol/{st['stocktwits']}", "Stocktwits", etype="social",
                                        important=w >= 3)
                        events.insert(0, ev)
                        new_events.append(ev)
            elif "sentiment" in prev.get(st["id"], {}):
                out["sentiment"] = prev[st["id"]]["sentiment"]
            mkt = market_mom.get(".TA" if st.get("ticker", "").endswith(".TA") else "")
            th_score = (analysis.get(st["id"]) or {}).get("score")
            score, reasons, dominant = score_stock(st, events, change, momentum, sentiment, now, weights, market_pct=mkt,
                                                   thesis=th_score if isinstance(th_score, (int, float)) else None)
            e_in = None
            e_date = (out.get("fund") or {}).get("earnings")
            if e_date:
                try:
                    e_in = (datetime.fromisoformat(e_date).date() - now.astimezone(IL).date()).days
                except ValueError:
                    pass
            acc_st = accuracy_for(forecasts, st["id"])
            if acc_st is not None and acc_st < 0.5:
                add_lesson(lessons, f"l-stock-cap-{st['id']}", now, f"הביטחון בתחזיות על {st['name']} הוגבל",
                           f"פחות ממחצית מתחזיות הכיוון על המניה פגעו ({round(acc_st * 100)}%).",
                           "עד שהרקורד ישתפר, תחזיות על המניה הזאת מוצגות בביטחון של 45% לכל היותר.", st["id"], sig=2, cat="calibration")
            made_from = (score, reasons, acc_st, now, conf_cap, e_in, habit_rates, trust, trust_record,
                         earn_rule if earn_rule and reacting_to_results(events, st["id"], now) else None,
                         fresh_filing(events, st["id"], now, file_rules) if file_rules else None)
            fc = make_forecast(*made_from)
            without = None
            if ny and ny.get("call"):      # what the call would have been is kept too, so the rule is graded live
                without, fc = fc["dir"], make_forecast(*made_from, newyork=ny)
            elif ahead:
                without, fc = fc["dir"], make_forecast(*made_from, early=ahead)
            mem = memory_for(events, st["id"], now, state.get("memory")) if state.get("memory") else None
            if mem:
                out["memory"] = mem
                fc = memory_call(fc, mem, (state.get("memory") or {}).get("test"))
            if open_day and "." not in (st.get("ticker") or ".") and st["id"] in prices:
                mine_o = outs.get(st["id"]) or {}
                open_calls[st["id"]] = {"dir": fc["dir"], "conf": fc["confidence"], "basis": fc["basis"], "pc": mine_o.get("pc") if mine_o.get("k") == "pre" else None,
                                        "am": next((f["dir"] for f in forecasts if f["id"] == f"{st['id']}-{today_il}"), None), "muted": bool(st.get("muted"))}
            old_fc = prev.get(st["id"], {}).get("forecast") or {}
            stands = bool(since and old_fc.get("basis") in PRICE_BASES and parse_iso(old_fc["at"]) >= since)
            out["forecast"] = old_fc if stands else fc      # fc is about the next session, and is the one recorded
            old_dir = old_fc.get("dir")
            if (old_dir in ("up", "down") and fc["dir"] in ("up", "down") and old_dir != fc["dir"] and not st.get("muted")
                    and fc["basis"] == "news" and old_fc.get("basis", "news") == "news"):
                alerts.append(f"🔄 <b>{esc(st['name'])}</b>: התחזית התהפכה\n{DIR_ICON[fc['dir']]} עכשיו {DIR_HE[fc['dir']]}"
                              f" (ביטחון {fc['confidence']}%)\n{esc(clip(fc['reason'], 300))}")
            fid = f"{st['id']}-{today_il}"
            reach = None
            if st["id"] in hist_by_id:
                # results due today: a company that publishes after the close moves tomorrow. Of one in Tel Aviv nothing was measured
                us = "." not in st["ticker"]
                hour_r = (((state.get("study") or {}).get("reach") or {}).get("results") or {}).get(st["ticker"])
                told_r = "out" if reacting_to_results(events, st["id"], now) else "" if e_in != 0 or hour_r == "after" else "due" if hour_r == "before" else None
                mine_r = (outs.get(st["id"]) or {}) if us else {}
                moved = mine_r.get("p") and future.get("after") == mine_r.get("after") and now - parse_iso(future["t"]) < timedelta(hours=3)
                reach = safe(reach_now, st["ticker"], hist_by_id[st["id"]][1], now, state.get("study"), told_r, mine_r.get("pc") if moved else None,
                             future.get("pc") if moved else None, (ny or {}).get("gap"), None if e_in is None else (e_date, hour_r))
            if reach and st["id"] in open_calls and reach["d"] == open_day:       # with the prices of this minute, before the morning's takes its place below
                open_calls[st["id"]].update({k: reach[k] for k in ("lo", "hi", "pLo", "pHi")})
            # on a holiday in New York nothing is recorded: the call of the day after is about the same session, and
            # one session would be graded twice
            weekday = now.astimezone(IL).weekday() < 5 and not ("." not in (st.get("ticker") or ".") and outside.closed_today(now))
            if (st["id"] in prices and weekday and hour_il >= FORECAST_HOUR
                    and not any(f["id"] == fid for f in forecasts)):
                for h in (1, 5):     # tomorrow, and a week ahead: does the signal last or fade?
                    forecasts.append({"id": fid if h == 1 else f"{fid}-w", "stockId": st["id"], "at": iso(now),
                                      "dir": fc["dir"], "score": fc["score"],
                                      "confidence": fc["confidence"] if h == 1 else fc.get("week", fc["confidence"]),
                                      "priceAt": round(prices[st["id"]][0], 2), "horizonDays": h, "outcome": None,
                                      "signal": dominant, "barDate": prices[st["id"]][1].date().isoformat(),
                                      "chg": round(change, 2) if change is not None else None,
                                      "basis": fc["basis"], "newsDir": fc.get("newsDir"),
                                      **({"without": without} if fc["basis"] in PRICE_BASES else {}),
                                      **({"lo": reach["lo"], "hi": reach["hi"], "rw": reach["why"]} if reach and h == 1 else {}),
                                      **({"lo": reach["week"]["lo"], "hi": reach["week"]["hi"]} if reach and h == 5 and reach.get("week") else {})})
            if reach:          # on the page: the range the call was given with, until its session closes
                said = next((f for f in forecasts if f["id"] == fid and "lo" in f and not f.get("outcome")), None)
                if said:
                    reach.update(lo=said["lo"], hi=said["hi"], why=said["rw"], at=said["at"], **{k: round(reach["ref"] * (1 + said[v] / 100), 2) for k, v in (("pLo", "lo"), ("pHi", "hi"))})
                out["reach"] = reach
                rest = safe(rest_of_day, out, ".TA" if st["ticker"].endswith(".TA") else "", now, state.get("study"))
                if rest:
                    out["rest"] = rest
            # The move is the last daily bar's, so the alert and the record are kept per bar. Until Dec 22 they
            # were kept per Israeli date: at every midnight the same bar alerted again, and the repeat took the
            # coming day's key, so that session's own alert was held back until the next midnight.
            bar_day = prices[st["id"]][1].date().isoformat() if st["id"] in prices else today_il
            if state.get("alertV") != 2 and st["id"] in prices:
                mend_move_keys(alerted, unexplained, st["id"], bar_day)
            swing = notify.usual_swing(hist_by_id[st["id"]][1]) if st["id"] in hist_by_id else None
            rec = sharp_log.get(st["id"]) or {}
            rec = rec if rec.get("bar") == bar_day else {}
            early = out_log.get(st["id"]) or {}
            before = hist_by_id[st["id"]][1][-2][0].date().isoformat() if st["id"] in hist_by_id else None
            told_early = bool(not rec and early and early.get("after") == before and before != bar_day)
            if told_early:       # reported before the open or the evening before: speak again only if it grew or turned
                rec = sharp_log[st["id"]] = {"bar": bar_day, "c": early["c"], "n": early["n"], "early": True}
            if change is not None and not rec and alerted.get(st["id"]) == bar_day:
                rec = sharp_log[st["id"]] = {"bar": bar_day, "c": round(change, 2), "n": 1}    # alerted before sizes were kept
            # An alert went out on this session before its dividend was known: it is taken back, once
            exday = out.get("exDiv") if st["id"] in hist_by_id else None
            money = money_of(st.get("currency"))
            told_ex = div_log.setdefault(st["id"], {}) if exday or (fund.get(st["id"]) or {}).get("div") else {}
            if exday and exday["a"] and rec and not rec.get("net"):
                if exday["y"] >= dividends.NOTE_SHARE and abs(rec["c"] - exday["raw"]) < abs(rec["c"] - change) and not st.get("muted"):
                    block = dividends.fix_block(esc(st["name"]), exday, rec["c"], change, today_il, money, pct)
                    heavy[block] = 5
                    alerts.append(block)
                    told_ex["ex"] = bar_day
                rec = sharp_log[st["id"]] = {"bar": bar_day, "c": round(change, 2), "n": rec.get("n", 1), "net": 1}
                for u in unexplained:              # the search for a reason ends here: this is the reason
                    if u["id"] == f"{st['id']}-{bar_day}" and not u.get("explainedBy"):
                        u.update(explainedBy=dividends.reason_he(exday, money), changePct=round(change, 2), exDiv=1)
            how = "" if change is None else notify.grew(rec["c"], change, swing, notify.outside_step(swing) if rec.get("early") else None) if rec else \
                "new" if notify.is_sharp(change, swing) else ""
            mv = {"id": f"{st['id']}-{bar_day}", "stockId": st["id"], "at": iso(now), "changePct": round(change or 0, 2),
                  "bar": bar_day}
            open_case = how or (rec and change is not None and notify.is_sharp(change, swing))
            if st["id"] in hist_by_id:
                mv["from"] = iso(_close_time(hist_by_id[st["id"]][1][-2][0], ".TA" if st["ticker"].endswith(".TA") else ""))
            why = best_reason(events, st["id"], mv) if open_case else None
            # a sharp move nobody explained: the alert says so, and the next scans keep digging
            if open_case and not any(u["id"] == mv["id"] for u in unexplained):
                if why:      # kept with its reason: once the reason aged, the same bar used to be reported as unexplained
                    mv["explainedBy"] = why["title"]
                unexplained.append(mv)
            if how and not st.get("muted") and rec.get("n", 0) < notify.SHARP_WORDS_MAX:
                alerted[st["id"]] = bar_day
                sharp_log[st["id"]] = {"bar": bar_day, "c": round(change, 2), "n": rec.get("n", 0) + 1,
                                       **({"net": 1} if exday and exday["a"] else {})}
                sharp.append({"st": st, "change": change, "swing": swing, "bar": bar_day, "how": how, "last": rec.get("c"),
                              "mv": mv, "ex": dividends.move_line(exday, money) if exday else ""})
                if exday and exday["a"]:
                    told_ex["ex"] = bar_day
            # the day itself: a trading app shows the dividend as a fall. The day before: what is about to happen
            if exday and exday["a"] and told_ex.get("ex") != bar_day and bar_day == today_il and not st.get("muted") \
                    and exday["y"] >= dividends.NOTE_SHARE and exday["raw"] <= -dividends.NOTE_SHARE:
                alerts.append(dividends.note_block(esc(st["name"]), exday, prices[st["id"]][0], change, money, pct))
                heavy[alerts[-1]] = 4
                told_ex["ex"] = bar_day
            ahead_d = (fund.get(st["id"]) or {}).get("div") or {}
            if st["id"] in hist_by_id and ahead_d.get("a") and ahead_d["d"] > max(today_il, bar_day) and not st.get("muted"):
                shut = (lambda d: False) if st["ticker"].endswith(".TA") else (lambda d: d in outside.calendar(d.year)[0])
                share = 100 * ahead_d["a"] / prices[st["id"]][0]
                if (share >= dividends.EVE_SHARE and told_ex.get("eve") != ahead_d["d"] and hour_il >= FORECAST_HOUR
                        and today_il >= dividends.session_before(ahead_d["d"], shut)):
                    alerts.append(dividends.eve_block(esc(st["name"]), ahead_d["a"], share, ahead_d["d"], today_il, money))
                    heavy[alerts[-1]] = 4
                    told_ex["eve"] = ahead_d["d"]
        stocks_out.append(out)

    update_reactions(events, hist_by_id, bench, REACT, now)
    reaction_lessons(lessons, now)
    judge_bars = {st["id"]: (".TA" if st["ticker"].endswith(".TA") else "", closes) for st, closes in hist}
    for f in forecasts:          # where could this call first have been acted on? the first live price after it
        q = quotes.get(f["stockId"])
        if (not f.get("outcome") and "fillPrice" not in f and q and paper.fresh(q, now)
                and parse_iso(q["t"]) > parse_iso(f["at"])):
            f["fillPrice"], f["fillAt"] = q["p"], q["t"]
    if not state.get("memV"):
        if state.get("judgeV"):                       # an existing install: say what changed (a new one never had the fault)
            add_lesson(lessons, "l-fix-memory-v1", now, "זיכרון החדשות הורחב מיום אחד ל-12 ימים",
                       "הבוט שמר רק את 400 הידיעות האחרונות של כל המניות יחד. שתי מניות עם סיקור כבד (Nvidia ו-Anthropic, "
                       "291 מתוך 400) דחקו החוצה את כל השאר בתוך כ-31 שעות. הציון של כל מניה, שנבנה לשקול חדשות לאורך "
                       "עשרה ימים, ראה בפועל יום אחד, ואף ידיעה לא נשארה מספיק זמן כדי שתגובת המחיר אחריה תימדד.",
                       "לכל מניה נשמרות עכשיו 40 הידיעות האחרונות שלה ועוד עד 50 חשובות (אותו סיפור לכל היותר פעמיים), "
                       "עד 12 ימים, ו-30 ימים לידיעה כבדת משקל עם השפעה ארוכה.", sig=3, cat="fix")
        state["memV"] = 1
    if state.get("judgeV") == 2 and judge_bars:      # judged before the close (see SETTLE_MIN): take the official close
        n_fix, n_flip = settle_closes(forecasts, judge_bars, weights, now)
        if n_fix:
            add_lesson(lessons, "l-fix-judging-v3", now, "בדיקת התחזיות עברה למחיר הסגירה הרשמי",
                       f"תחזיות על מניות תל אביב נבדקו ב-17:00, כ-25 דקות לפני סוף המסחר, ותחזיות על מניות ארה\"ב "
                       f"נבדקו בדקת הסגירה עצמה, לפני שהתקבל מחיר הסגירה הרשמי. ב-{n_fix} בדיקות המחיר עודכן "
                       f"למחיר הסגירה הרשמי (ההפרש הגיע עד כ-3%), ו-{n_flip} תוצאות השתנו.",
                       "כל תחזית נבדקת עכשיו כ-35 דקות אחרי סוף המסחר בשוק שלה (18:00 בתל אביב, 14:25 ביום שישי, "
                       "16:35 שעון ניו יורק), מול מחיר הסגירה הרשמי.", sig=2, cat="fix")
        state["judgeV"] = JUDGE_V
    if state.get("judgeV") != JUDGE_V and judge_bars:
        if any(f.get("outcome") for f in forecasts):
            n_ch, n_dup, n_gone = rejudge(forecasts, judge_bars, weights, lessons, now)
            if n_ch or n_dup:
                add_lesson(lessons, "l-fix-judging-v2", now, "תוקנה שגיאה בבדיקת התחזיות עצמה",
                           f"תחזיות הבוקר על מניות תל אביב נבדקו מול יום מסחר שהסתיים לפני שהתחזית ניתנה, כי נתוני "
                           f"היום הקודם חסרו לפני פתיחת המסחר. בנוסף נספרו תחזיות כפולות על אותו יום מסחר. "
                           f"{n_ch} בדיקות השתנו, {n_dup} כפילויות הוסרו, {n_gone} לקחי החטאה בוטלו.",
                           "כל תחזית נבדקת עכשיו מול יום המסחר הראשון שנפתח אחריה, ומחיר הייחוס הוא הסגירה שלפניו. "
                           "נתוני יום חסרים מושלמים מסריקות קודמות. אחוזי הפגיעה, משקלי האותות והכיול חושבו מחדש, "
                           "והשוואת השיפור היומי מתחילה מחדש מהיום.", sig=3, cat="fix")
                state["kpi"] = []                 # the earlier snapshots were taken with the wrong verdicts
        state["judgeV"] = JUDGE_V
    n_div, n_turn = safe(amend_dividends, forecasts, judge_bars, weights, now, default=(0, 0))
    if n_turn:
        add_lesson(lessons, f"l-fix-dividend-{today_il}", now, "יום אקס של דיבידנד נספר כירידה של המניה",
                   "ביום האקס המניה נסחרת לראשונה בלי הדיבידנד, ולכן המחיר יורד בערך בסכום שלו. זו לא ירידה: הכסף משולם "
                   f"למי שהחזיק בה. הבוט ספר את זה כירידה, ולכן {n_div} תחזיות נבדקו מול שינוי שלא היה, ו-{n_turn} מהן קיבלו "
                   "תוצאה הפוכה.", "השינוי היומי, ההרגל של המניה, בדיקת התחזיות וחשבון הדמה מחושבים עכשיו אחרי ניכוי "
                   "הדיבידנד, כמו בבורסה. התחזיות האלה נבדקו מחדש.", sig=3, cat="fix")
    resolve_forecasts(forecasts, prices, now, weights, judge_bars)
    post_mortems(forecasts, events, stocks_by_id, lessons, now)
    weight_lessons(weights, lessons, now)
    model["confCap"] = calibrate(forecasts, model, lessons, now)
    model["calibration"] = {str(k): v for k, v in calibration(forecasts).items()}
    # Frozen: the replay has only a few days of archived news to work with, and the record that decides how
    # far news calls are trusted needs one fixed scoring method. It comes back when the archive is deep enough.
    if TUNE_ENABLED and model.get("tunedOn") != today_il and hour_il >= 6 and hist:
        new_params, info = tune(dict(PARAMS), hist, events, weights, lessons, now)
        model.update(params=new_params, backtest=info, tunedOn=today_il, tunedAt=iso(now))
    model.setdefault("params", dict(PARAMS))
    forecasts = sorted(forecasts, key=lambda f: f["at"], reverse=True)[:MAX_FORECASTS]

    # paper trading on the recorded forecasts: a simulation, no broker, no real money
    names = {st["id"]: st["name"] for st in watch["stocks"]}
    avoid = list(state.get("paperAvoid") or [])
    stepped = safe(paper.step, state.get("paper"), [
        {"id": st["id"], "name": st["name"], "traded": st.get("status") == "traded" and bool(st.get("ticker"))}
        for st in watch["stocks"]], forecasts, quotes, fx, now, avoid,
        {sid: [(x["bar"], x["a"]) for x in exs] for sid, exs in EXDIV.items()})
    paper_state = stepped[0] if stepped else state.get("paper")
    paper_sum = safe(paper.summary, paper_state, names, now)
    if paper_sum:
        paper_sum["avoid"] = safe(paper_lessons, paper_sum, lessons, avoid, now, default=avoid)

    # evidence for learning: years of bars, every classified event, dated filings (kept on the research branch)
    got_bf = safe(backfill_step, state.get("backfill"), watch["stocks"], stocks_by_id, now, today_il,
                  lambda: {e["stockId"] for e in (research.load(research.ARCHIVE, {}) or {}).get("events") or [] if e.get("via") == "backfill"})
    old_news, retell = [], []
    if got_bf:
        state["backfill"], old_news = got_bf
        retell = late_retell(state["backfill"], analysis)
    res_info = safe(research.step, watch["stocks"], events + shown + old_news, {k: v for k, v in (state.get("cik") or {}).items()
                                                                          if not k.startswith("_")}, now,
                    research.fetch_daily, fetch_sec_recent if secret("SEC_CONTACT_EMAIL") else None, today_il,
                    research.fetch_hours, lambda e: told_long_ago(e, filed_dates.get((stocks_by_id.get(e["stockId"]) or {}).get("ticker")) or {},
                                                                  [parse_iso(x) for x in [*(filed_at.get(e["stockId"]) or []),
                                                                   *((filed_dates.get((stocks_by_id.get(e["stockId"]) or {}).get("ticker")) or {}).get("filed") or [])]],
                                                                  results_on.get(e["stockId"]), own_words(stocks_by_id.get(e["stockId"]))),
                    (CLOCK_V, lambda rows: mend_times(rows, {})))
    if res_info:
        mem = res_info.pop("memory", None)
        if mem and not mem.get("error"):
            state["memory"] = mem                 # the full memory stays in the state; the site gets its test
            res_info["memory"] = {"stories": mem.get("stories"), "test": mem.get("test")}
        state["research"] = res_info
    # the owner's own idea, that Bank Hapoalim rises on Tuesdays, followed through 2027 beside all this (tuesday.py)
    tue = safe(follow_tuesdays, state.get("tuesday"), hist_by_id, now, default=state.get("tuesday"))
    if (tue or {}).get("pastOn") != today_il:
        tue = safe(lambda: tuesday.look_back(tue, ((research.load(research.BARS, {}) or {}).get("t") or {}).get(tuesday.TICKER), today_il), default=tue)
    tue_sum = safe(tuesday.summary, tue)
    study = safe(study_step, state.get("study"), res_info, watch["stocks"], today_il, hour_il)
    if study:
        state["study"] = study

    # full written analysis per company, refreshed once a day (or supplied by Claude in analysis.json)
    fresh_thesis = daily_thesis(watch["stocks"], stocks_out, events, forecasts, analysis, now, hist_by_id,
                                lambda: (research.load(research.ARCHIVE, {}) or {}).get("events"), fund, state.get("war"))
    if retell and state.get("backfill"):
        state["backfill"]["retold"] = state["backfill"].get("retold", []) + [sid for sid in retell if (analysis.get(sid) or {}).get("v") == THESIS_V]
    may_ring = {e["id"] for e in new_events if e.get("important") and not (stocks_by_id.get(e["stockId"]) or {}).get("muted")}
    read_over = SLIPS_ON and safe(proof_theses, state, analysis, now)
    fresh_thesis = safe(tidy_theses, analysis) or fresh_thesis
    if (MEND_LIVE and safe(mend, events, analysis, may_ring, state, now)) or fresh_thesis or read_over:
        ANALYSIS.write_text(research.to_json(analysis, indent=1, separators=(",", ": ")), encoding="utf-8")
    for out in stocks_out:
        if out["id"] in analysis:
            out["thesis"] = analysis[out["id"]]

    for e in events:    # older keyword-sorted headlines carried a bare label instead of an explanation
        if e.get("classifiedBy") == "rules" and str(e.get("summary", "")).startswith("סווג לפי"):
            e["summary"] = WHY_HE.get(e.get("rule") or "other", "")
        for k in ("titleHe", "summary", "effect"):       # stored before right_word looked at what comes in
            if e.get(k):
                e[k] = right_word(e[k], f"{e['title']} {e.get('titleHe') or ''}")
        if e.get("titleHe") and HEB_RE.search(e["title"]) and not ABROAD_HE.search(e.get("source") or "-"):      # and before a paper's words were its own
            e["titleHe"] = clip(own_hebrew(e["title"], e["titleHe"], e.get("source") or ""), 300)
    earn = state.get("earn") or {}
    for out in stocks_out:
        F = out.get("fund") or {}
        e_day = F.get("earnings")
        if not e_day or out["id"] not in hist_by_id:
            continue
        try:
            ed = datetime.fromisoformat(e_day).date()
        except ValueError:
            continue
        rec = earn.setdefault(out["id"], {})
        today = now.astimezone(IL).date()
        us_stock = not hist_by_id[out["id"]][0].endswith(".TA")
        past = (REACT.get("byStock") or {}).get(out["id"], {}).get("earnings")
        if (ed - today).days == 1 and hour_il >= 17 and rec.get("pre") != e_day:
            rec["pre"] = e_day
            lines = [f"📅 <b>{esc(out['name'])}</b>: דוחות מחר ({ed.strftime('%d.%m')})"]
            if isinstance(F.get("epsEst"), (int, float)):
                lines.append(f"צפי האנליסטים: רווח למניה {F['epsEst']:.2f}"
                             + (f", הכנסות {F['revEst'] / 1e9:.2f} מיליארד" if isinstance(F.get("revEst"), (int, float)) else ""))
            if past and past.get("n"):
                lines.append(f"בעבר, ביום שאחרי הדוחות המניה זזה בממוצע ±{past['abs'] / past['n']:.1f}% ({past['n']} מקרים).")
            th = (out.get("thesis") or {}).get("watch") or []
            if th:
                lines.append("<b>מה לבדוק:</b>")
                lines += [f"• {esc(x)}" for x in th[:3]]
            prev = ask_model(THESIS_MODELS, "You preview a company's upcoming quarterly results for a private investor, in Hebrew, "
                             "in 2-3 short sentences: what the market expects and the one or two numbers that matter most. "
                             'No advice. Return only JSON: {"text": "..."}',
                             json.dumps({"company": out.get("nameEn") or out["name"], "date": e_day,
                                         "eps_estimate": F.get("epsEst"), "revenue_estimate": F.get("revEst"),
                                         "recent": [e.get("titleHe") or e["title"] for e in events
                                                    if e["stockId"] == out["id"]][:6]}, ensure_ascii=False),
                             max_tokens=500) if llm_ready() else None
            if prev and prev.get("text"):
                lines.append(esc(clip(clean_he(prev["text"]), 500)))
            alerts.append("\n".join(lines))
            note = html.unescape(re.sub(r"<[^>]+>", "", " ".join(lines[1:]))).replace("• ", "")
            out["earningsNote"] = {"kind": "pre", "date": e_day, "text": note}
        done_hour = 23 if us_stock else 18
        if 1 <= (today - ed).days <= 3 and (hour_il >= done_hour or (today - ed).days >= 2) and rec.get("post") != e_day:
            closes = hist_by_id[out["id"]][1]
            before = [c for t, c in closes if t.date() < ed]
            after = [c for t, c in closes if t.date() > ed] or [c for t, c in closes if t.date() == ed]
            if before and after:
                rec["post"] = e_day
                move = (after[-1] / before[-1] - 1) * 100
                heads = [e.get("titleHe") or e["title"] for e in events if e["stockId"] == out["id"]
                         and e.get("rule") == "earnings" and (now - parse_iso(e["at"])) < timedelta(days=4)][:3]
                text = (f"📊 <b>{esc(out['name'])}</b>: סיכום דוחות ({ed.strftime('%d.%m')})\n"
                        f"המניה זזה {pct(move)} מאז הסגירה שלפני הדוחות.")
                if heads:
                    text += "\n" + "\n".join("• " + esc(clip(x, 200)) for x in heads)
                alerts.append(text)
                rec["recap"] = {"date": e_day, "move": round(move, 2), "headlines": heads}
        if rec.get("recap") and (today - datetime.fromisoformat(rec["recap"]["date"]).date()).days <= 10:
            out["earningsNote"] = dict(rec["recap"], kind="post")
    state["earn"] = earn

    weekly = None
    iso_week = now.astimezone(IL).strftime("%G-%V")
    if now.astimezone(IL).weekday() == 5 and hour_il >= 20 and state.get("weeklySent") != iso_week:
        state["weeklySent"] = iso_week
        weekly = weekly_report(stocks_out, forecasts, events, lessons, hist_by_id, now)
        alerts.append(weekly)
        state["weeklyText"] = {"at": iso(now), "text": html.unescape(re.sub(r"<[^>]+>", "", weekly))}

    safe(redo_hebrew, events, stocks_by_id, state)
    # every headline gets a Hebrew version: the model's, or the free translation service's
    wrong = [e for e in events if e.get("titleHe") and e.get("classifiedBy") == "model" and not e.get("heBy")
             and wrong_name(e["title"], e["titleHe"], stocks_by_id.get(e["stockId"], {}))]
    for e in wrong[:TRANSLATE_PER_RUN]:          # stored before the reader's Hebrew was checked for the company's name
        he = safe(translate_he, e["title"])
        if he:
            e["titleHe"], e["heBy"] = he, "machine"
    todo = [e for e in events if not e.get("titleHe")]
    for e in todo:
        if HEB_RE.search(e["title"]):
            e["titleHe"] = OUTLET_HE.sub("", e["title"]).strip() or e["title"]
    for e in [e for e in todo if not e.get("titleHe")][:TRANSLATE_PER_RUN]:
        he = safe(translate_he, e["title"])
        if he:
            e["titleHe"], e["heBy"] = he, "machine"
    group_stories(events, {st["id"]: st.get("match", []) + [st.get("nameEn", ""), st["name"]] for st in watch["stocks"]})
    for e in events:
        ex = expectation(e)
        if ex:
            e["expect"] = ex
        else:
            e.pop("expect", None)

    for e in events:
        for k in ("titleHe", "summary", "effect"):
            if e.get(k) and HEB_RE.search(e[k]):
                e[k] = clean_he(e[k])
    # Sharp moves, now that every stock's change is known: what did its sector and its market do on that session?
    for m in sharp:
        st = m["st"]
        side = ".TA" if st["ticker"].endswith(".TA") else ""
        peers = [(o["name"], o["changePct"], o["id"]) for o in stocks_out
                 if o["id"] != st["id"] and "changePct" in o and o.get("barDate") == m["bar"]
                 and SECTOR_OF.get(o.get("category"), o.get("category")) == SECTOR_OF.get(st.get("category"), st.get("category"))
                 and st.get("category") not in (None, "other")
                 and (stocks_by_id[o["id"]].get("ticker") or "").endswith(".TA") == bool(side)]
        if len(peers) < 2:
            peers += safe(kin_moves, st, m["bar"], default=[]) or []
        index = index_move(bench.get(BENCH[side]), m["bar"])
        why = best_reason(events, st["id"], m["mv"], [p[2] for p in peers],
                          notify.sector_view(m["change"], [p[1] for p in peers], index), st.get("category"))
        block = notify.sharp_block(st["name"], m["change"], m["swing"], m["bar"] == today_il, m["how"], m["last"],
                                   [p[:2] for p in peers], index, side, st.get("category"),
                                   why and clip(why.get("titleHe") or why["title"], 200),
                                   about=reason_from(why, st["id"], names), behind=war_behind(state.get("war"), st, now))
        if m.get("ex"):
            block += "\n" + m["ex"]
        rest, money = next((o.get("rest") for o in stocks_out if o["id"] == st["id"]), None), money_of(st.get("currency"))
        if rest and m["bar"] == rest["d"]:           # will it hold until the close? by what such days did from this hour on
            block += "\n" + nowcast.line(rest, (money(rest["pLo"]), money(rest["pHi"])) if "pLo" in rest else None)
        heavy[block] = 5
        alerts.append(block)
    spy = safe(fetch_outside, "SPY") if early_moves else None
    for m in early_moves:            # the same, for New York outside regular hours
        st, o = m["st"], m["o"]
        sector = SECTOR_OF.get(st.get("category"), st.get("category"))
        peers = [(p["name"], outs[p["id"]]["pc"], p["id"]) for p in watch["stocks"]
                 if p["id"] != st["id"] and outs.get(p["id"], {}).get("p") and outs[p["id"]]["after"] == o["after"]
                 and outs[p["id"]]["k"] == o["k"] and sector not in (None, "other")
                 and SECTOR_OF.get(p.get("category"), p.get("category")) == sector]
        market = safe(outside.latest, spy, o["after"], outside.last_regular(spy, o["after"]), now) if spy else None
        index = (market or {}).get("pc")
        mv = {"at": iso(now), "changePct": o["held"], "from": iso(_close_time(datetime.fromisoformat(o["after"]), ""))}
        why = best_reason(events, st["id"], mv, [p[2] for p in peers],
                          notify.sector_view(o["pc"], [p[1] for p in peers], index), st.get("category"))
        block = notify.sharp_block(st["name"], o["pc"], m["swing"], False, m["how"], m["last"], [p[:2] for p in peers],
                                   index, "", st.get("category"), why and clip(why.get("titleHe") or why["title"], 200), o["k"],
                                   reason_from(why, st["id"], names), war_behind(state.get("war"), st, now))
        heavy[block] = 5
        alerts.append(block)
    # once a day the bot looks itself over: what is missing, stuck or impossible in what it holds (checkup.py)
    book_c = state.get("checkup") or {}
    if hour_il >= checkup.HOUR and book_c.get("day") != today_il:
        book_c = dict(book_c, feeds=checkup.feeds(book_c.get("feeds"), (state.get("more") or {}).get("status")))
        found_c = safe(checkup.look, now, now.astimezone(IL), stocks_out, forecasts, dict(state, checkup=book_c), events, SOURCE_NAMES)
        if found_c is not None:
            fresh_c, kept_c = checkup.step(book_c, found_c, today_il)
            state["checkup"] = dict(kept_c, feeds=book_c["feeds"], at=iso(now))
            block = checkup.message(fresh_c, esc)
            if block:
                heavy[block] = 3
                alerts.append(block)
    # alerts of the last day that are known by now to have been old stories: said once
    back = safe(amend.take_back, told_log, events + shown, iso(now)) or []
    if amend.recent(back, now):
        block = amend.message(amend.recent(back, now), dict({s["id"]: s["name"] for s in watch["stocks"]}, macro="מאקרו"), esc, old_day)
        heavy[block] = 4
        alerts.append(block)
    # one alert per story: when several outlets report the same thing, the best report speaks for all of them
    told = list(state.get("toldStories") or [])
    late_why = {e["id"]: (e, mv) for e, mv in found_why if not mv.get("exDiv")}
    by_story = {}
    for e in new_events:
        if e["important"] and not stocks_by_id.get(e["stockId"], {}).get("muted"):
            if e.get("story") in told:       # until Dec 23 it was left without a mark, so nobody could see it was dropped
                e["noAlert"] = "again"
            else:
                by_story.setdefault(e.get("story") or e["id"], []).append(e)
    weigh = notify.term_weights(x["title"] for x in events) if by_story else None
    priced = {s["id"] for s in traded}
    ready, spoken = [], amend.standing(told_log)
    for story, group in by_story.items():
        for x in group:                  # a report of a price move does not ring, nor does it speak for its story's others
            if notify.only_a_move(x, x["stockId"] in priced):
                x["noAlert"] = "move"
        group = sorted((x for x in group if x.get("noAlert") != "move"), key=lambda x: (-x.get("weight", 1), -x.get("quality", 0)))
        if not group:
            continue
        e = group[0]
        held_back = notify.hold_back(e, spoken, now, own_words(stocks_by_id.get(e["stockId"])), weigh)
        if not held_back and amend.doubted(e, state.get("marks"), now) and not {x["source"] for x in [*group, *(u for u in events if u.get("story") == story)]} - {e["source"]}:
            held_back = "doubt"
        if held_back:                    # kept on the site and in the next summary, without an alert of its own
            for x in group:
                x["noAlert"] = held_back
            if held_back == "again":     # an old report does not close its story: a fresh one on it may still alert
                told.append(story)
            continue
        notify.remember(spoken, e, iso(now))
        ready.append((story, group))
    # The second look: the model, given every alert of the last three days on any company, says which of these tell
    # something the owner has already got. Without its answer, or when the words do not bear it out, they ring.
    judged, before = list(state.get("judged") or []), amend.standing(told_log)
    ready.sort(key=lambda g: (-g[1][0].get("weight", 1), g[1][0]["stockId"] == "macro", -g[1][0].get("quality", 0)))
    en_names = {s["id"]: s.get("nameEn") or s["name"] for s in watch["stocks"]}
    # every report is looked at, the best of each story first: the stories are put together loosely, and what is said of one
    # report must not silence another that tells something else
    reports = [x for _, _, x in sorted(((n, k, x) for k, (_, g) in enumerate(ready) for n, x in enumerate(g)), key=lambda r: r[:2])][:JUDGE_ITEMS]
    looks = safe(second_look, reports, before, en_names, now) if LOOK_LIVE and ready and not first_run else None
    borne(looks, reports, stocks_by_id, weigh, before)
    rang = set()
    for story, group in ready:
        for x in group:
            silent = verdict(looks, x["id"], rang)
            if silent:                   # its story stays open: a later report in it is looked at on its own, and may be the next step
                x["noAlert"], x["look"] = silent, 1
                judged.append(look_row(iso(now), x, silent, looks.get(x["id"])))
        group = [x for x in group if not x.get("look")]
        if not group:
            continue
        e = group[0]
        if looks is not None:
            judged.append(look_row(iso(now), e, "rang", looks.get(e["id"])))
        rang.add(e["id"])
        others = {x["source"] for x in events if x.get("story") == story and x["source"] != e["source"]}
        told.append(story)
        notify.remember(told_log, e, iso(now))
        who = names.get(e["stockId"], "מאקרו")
        lean = {"up": "נוטה לעלייה", "down": "נוטה לירידה", "flat": "כיוון לא ברור"}[e["impact"]]
        lines = [f"{DIR_ICON[e['impact']]} <b>{esc(who)}</b> · {esc(e['label'])} · {lean}",
                 f"<b>{esc(e.get('titleHe') or bare_title(e['title'], e.get('source', '')))}</b>"]
        mv = next((late_why.pop(x["id"])[1] for x in group if x["id"] in late_why), None)
        if mv:
            lines.append(f"🔎 זו סיבה אפשרית לתנועה {move_day(mv, today_il)} ({pct(mv['changePct'])})")
        if e.get("summary"):
            lines.append(f"💡 {esc(e['summary'])}")
        if e.get("effect"):
            lines.append(f"📈 {esc(e['effect'])}")
        ex = e.get("expect") or {}
        if ex.get("src") == "learned" and "avg" in ex:
            lines.append(f"📊 בעבר: {pct(ex['avg'])} בממוצע ביום שאחרי ({ex['n']} מקרים, {ex['hit']}% בכיוון הצפוי)")
        src = f'🔗 <a href="{html.escape(e["url"])}">{esc(e.get("source") or "לכתבה")}</a>'
        if others:
            src += " · דווח גם במקור נוסף" if len(others) == 1 else f" · דווח גם ב-{len(others)} מקורות נוספים"
        if notify.age_line(e["at"], now):
            lines.append(notify.age_line(e["at"], now))
        if len({x["source"] for x in group}) + len(others) < 2 and not (safe(told_by, e, [*kept_rows(), *events], stocks_by_id, weigh) or (True,))[0]:
            lines.append("⚠️ נמצאה באיחור ורק באתר הזה. ייתכן שזו כתבה ישנה שקיבלה תאריך חדש")
        lines.append(src)
        heavy["\n".join(lines)] = e.get("weight", 1)
        alerts.append("\n".join(lines))
    state["toldStories"] = told[-400:]
    # The owner was told "no reason found" about these moves: when one turns up, say so. Until Dec 22 it only
    # became a lesson on the site.
    for e, mv in late_why.values():
        block = "\n".join([f"🔎 <b>{esc(names.get(e['stockId'], ''))}</b>: נמצאה סיבה אפשרית לתנועה {move_day(mv, today_il)} ({pct(mv['changePct'])})",
                           f"<b>{esc(e.get('titleHe') or bare_title(e['title'], e.get('source', '')))}</b>"]
                          + ([f"💡 {esc(e['summary'])}"] if e.get("summary") else [])
                          + [x for x in [notify.age_line(e["at"], now)] if x]
                          + [f'🔗 <a href="{html.escape(e["url"])}">{esc(e.get("source") or "לכתבה")}</a>'])
        heavy[block] = 4
        alerts.append(block)

    if open_day and preopen.enough(open_calls) and not first_run:
        state["preopen"] = preopen.record(state.get("preopen"), open_day, open_calls, iso(now))
        heard = {k: v for k, v in open_calls.items() if not v["muted"]}
        if heard and not state["preopen"].get("off") and not notify.is_quiet(now, notify.quiet_window(state.get("quiet"))):
            block = preopen.message(heard, {k: esc(v) for k, v in names.items()}, now, state.get("study"), state["preopen"]["rows"], pct)
            heavy[block] = 5
            alerts.insert(0, block)
    search_info = search_summary(state, ai_terms, learned, now, events)
    kpis = [k for k in (state.get("kpi") or []) if k.get("date") != today_il]
    snap = safe(kpi_snapshot, forecasts, search_info, paper_sum, lessons, model, now)
    kpis = (kpis + ([snap] if snap else []))[-90:]
    # Quiet hours: what was built now waits for one message when they end. A price the owner asked about does not.
    window = notify.quiet_window(state.get("quiet"))
    quiet = notify.is_quiet(now, window) and not first_run
    held, night, built = list(state.get("held") or []), [], len(alerts)
    if quiet:
        wait = [a for a in alerts if not a.startswith(notify.URGENT)]
        held = (held + [{"at": iso(now), "w": heavy.get(a, 3), "text": a} for a in wait])[-notify.HELD_KEEP:]
        alerts = [a for a in alerts if a.startswith(notify.URGENT)]
    elif held:
        night, held = [dict(r, text=right_word(r["text"], r["text"])) for r in held], []
    digest_key = f"{today_il}-{hour_il}"
    state["war"] = safe(war_record, state.get("war"), stocks_out, events, now, default=state.get("war"))
    began = state["war"] if state["war"] and now < parse_iso(state["war"]["until"]) else None
    message, summary = None, []
    if first_run:
        parts_msg = [f"✅ <b>מעקב המניות הופעל</b>\n{len(stocks_out)} מניות במעקב. מעכשיו יגיעו לכאן התראות וסיכומים."]
    else:
        morning = notify.night_blocks(night) if night else []
        parts_msg = morning + alerts[:10]
        if len(alerts) > 10:     # the rest used to be dropped without a word, though each was marked as sent
            parts_msg.append(f"ועוד {len(alerts) - 10} התראות בסריקה הזאת, כולן באתר: {SITE_URL}")
        if hour_il in DIGEST_HOURS and state.get("lastDigest") != digest_key:
            opened = safe(preopen.morning, state.get("preopen")) if hour_il == DIGEST_HOURS[0] else ""
            due = safe(dates_ahead.morning, now, stocks_out, esc, default=[]) if hour_il == DIGEST_HOURS[0] else []
            summary.append(digest(stocks_out, events, now, [*market_line(bench, future, now), *([opened] if opened else []), *(due or [])]))
            if hour_il == DIGEST_HOURS[0]:
                summary += [x for x in [safe(reach_block, stocks_out, forecasts, now, events), safe(war_block, began, now)] if x]
            else:                      # a market is open: where its stocks are likely to end the day, kept for all of them and told of the owner's main ones
                state["ending"] = nowcast.record(state.get("ending"), [dict({"d": s["rest"]["d"], "s": s["id"], "t": hour_il, "mv": s["changePct"]}, **{k: s["rest"][k] for k in ("up", "lo", "hi") if k in s["rest"]})
                                                                       for s in stocks_out if s.get("rest")])
                summary += [x for x in [safe(ending_block, stocks_out, nowcast.NOTE in summary[-1])] if x]
            if hour_il == DIGEST_HOURS[-1] and kpis:   # the evening digest carries the day's improvement report
                report = safe(improvement_report, kpis, lessons, paper_sum, now, state.get("study"), state.get("research"), forecasts)
                if report:
                    summary.append(report)
                summary += [x for x in [safe(tuesday.evening, tue_sum, today_il, pct), safe(dates_ahead.runs_out, now)] if x]
        if not quiet:
            parts_msg, summary = parts_msg + summary, []
    message = "\n\n".join(parts_msg + summary) or None
    if hour_il in DIGEST_HOURS:
        state["lastDigest"] = digest_key
    # what Telegram did not take in earlier scans goes first; in the quiet hours it joins what waits for the morning
    early = [r for r in state.get("unsent") or [] if now - parse_iso(r["at"]) < timedelta(hours=UNSENT_HOURS)]
    if quiet:
        held += [{"at": r["at"], "text": r["text"], "w": r.get("w", 4)} for r in early if not r["text"].startswith(notify.URGENT)]
        held = held[-notify.HELD_KEEP:]
        early = [r for r in early if r["text"].startswith(notify.URGENT)]
    batch = [(late_block(r), dict(r, text=late_block(r), late=True)) for r in early] + \
            [(b, {"at": iso(now), "text": b, "w": heavy.get(b, 4)}) for b in parts_msg]
    left = send_all([b for b, _ in batch]) if batch else []
    if night and morning[0] in left:       # the morning message did not go out: the next scan puts it together again
        held, left = night, [b for b in left if b not in morning]
    unsent = [r for b, r in batch if b in left][-UNSENT_KEEP:]
    sent = len(left) < len(batch) - (len(morning) if night and held else 0)
    if summary:                  # a summary whose hour falls inside the quiet hours arrives without a sound
        TG["silent"] = True
        missed = send_all(summary)
        unsent += [{"at": iso(now), "text": b, "w": 4} for b in missed]
        sent = sent or len(missed) < len(summary)
        TG["silent"] = False
    if sent:
        state["lastAlert"] = iso(now)
    if not first_run and (alerts or (night and sent)):
        safe(push_all, state, ([notify.night_push(night)] if night and sent else []) + alerts[:10])

    # What was not looked at before it rang, or was kept from ringing by the rules, is looked at now, for the record
    # ("judged"). A scan that read headlines has no time left for it (on its first afternoon that skipped nine of
    # twelve), so they wait for the next one that has, and are then judged by what had been told before their own scan.
    look_later = [b for b in state.get("lookLater") or [] if now - parse_iso(b["at"]) < timedelta(hours=LOOK_WAIT_HOURS)]
    asked = [e for e in new_events if e["important"] and not stocks_by_id.get(e["stockId"], {}).get("muted")
             and e.get("noAlert") not in ("old", "move", "talk") and e["id"] not in (looks or {})]
    asked.sort(key=lambda x: (-x.get("weight", 1), x["stockId"] == "macro", -x.get("quality", 0)))
    if asked and not first_run:
        look_later.append({"at": iso(now), "items": [dict({k: e.get(k) for k in ("id", "stockId", "title", "source", "weight")}, live=e.get("noAlert") or "")
                                                     for e in asked[:JUDGE_ITEMS]]})
    while look_later:
        batch = look_later[0]
        late = safe(lambda: second_look(batch["items"], [t for t in amend.standing(told_log) if t["at"] < batch["at"]], en_names, now, record=True))
        if late is None:
            break
        look_later.pop(0)
        borne(late, batch["items"], stocks_by_id, weigh or notify.term_weights(x["title"] for x in events), told_log)
        judged += [look_row(batch["at"], e, e["live"], late.get(e["id"])) for e in batch["items"]]
    judged = judged[-JUDGED_KEEP:]
    if not MEND_LIVE:                      # the messages are out: what would it correct, and how?
        safe(mend, events, analysis, set(), state, now)

    if watch_changed:
        WATCH.write_text(json.dumps(watch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    bot = safe(bot_name, state, today_il)
    prov = llm_provider()
    model["reader"] = {"name": prov["name"] if prov else None, "callsToday": BUDGET["used"],
                       "byModel": sum(e.get("classifiedBy") == "model" for e in events),
                       "model": LLM.get("model"), "ok": LLM.get("ok"), "error": LLM.get("error"),
                       "exhausted": bool(LLM.get("exhausted")), "badKey": bool(LLM.get("badKey")),
                       "readToday": LLM.get("readN", 0), "keptToday": LLM.get("keptN", 0),
                       "lostToday": LLM.get("lostN", 0), "lostRepToday": LLM.get("lostRepN", 0),
                       "waiting": len(state.get("waiting") or []),
                       "waitingNew": sum(not e.get("rep") for e in state.get("waiting") or []),
                       "mendedToday": LLM.get("mended", 0), "cap": MODEL_DAILY_CAP - JUDGE_DAILY - MODEL_RESERVE,
                       "readCalls": CALLS.get("read", 0), "backfillCalls": CALLS.get("backfill", 0),
                       "judgeCalls": CALLS.get("judge", 0),
                       "otherCalls": max(0, BUDGET["used"] - CALLS.get("read", 0) - CALLS.get("backfill", 0) - CALLS.get("judge", 0)),
                       "capTotal": MODEL_DAILY_CAP}
    if NEWS["fail"] >= 5 and NEWS["ok"] == 0:      # the news source is refusing us: give it a quarter of an hour
        state["newsPauseUntil"] = iso(now + timedelta(minutes=15))
    elif not NEWS["paused"]:
        state.pop("newsPauseUntil", None)
    top_sources = dict(sorted((REACT.get("bySource") or {}).items(), key=lambda kv: -kv[1]["n"])[:15])
    reactions = {k: REACT.get(k) or {} for k in ("byType", "byType3", "byTypeC", "byStock", "byReader")}
    reactions["bySource"] = top_sources
    took, asking = round(time.monotonic() - CLOCK["start"]), round(CLOCK["model"])
    if took - asking >= SLOW_SCAN or SEARCH["cut"] or net.dropped():          # the limits of net.py keep a slow network from showing in the time alone
        state["slowScans"] = ((state.get("slowScans") or []) + [{"at": iso(now), "n": scan_n, "sec": took - asking, "on": net.spent(), **({"cut": SEARCH["cut"]} if SEARCH["cut"] else {}),
                                                                  **({"gone": net.dropped()} if net.dropped() else {})}])[-30:]
    public = {"meta": {"lastRun": iso(now), "took": took, "asking": asking, "newEvents": len(new_events), "alertSent": sent,
                       "telegram": telegram_state(), "newsPaused": NEWS["paused"], "sources": sources_state,
                       "newYork": {s["ticker"]: {"got": (dual.get(s["ticker"]) or {}).get("got"),
                                                 "day": ((dual.get(s["ticker"]) or {}).get("away") or {}).get("d", [None])[-1]}
                                   for s in watch["stocks"] if s.get("ticker") in fmodel.DUAL},
                       "weekly": state.get("weeklyText"), "bot": bot, "tgTo": (state.get("tgBot") or {}).get("to"),
                       "lastAlert": state.get("lastAlert"),
                       "quiet": state.get("quiet") or notify.QUIET_DEFAULT, "held": len(held),
                       "pushKey": safe(webpush.public_key, secret("TELEGRAM_TOKEN")) if secret("TELEGRAM_TOKEN") else None,
                       "pushOn": len(state.get("push") or []), "lastPush": state.get("lastPush"),
                       "market": {"sp500_5d": market_mom.get(""), "ta125_5d": market_mom.get(".TA"),
                                  "sp500": day_change(bench.get("^GSPC")), "ta125": day_change(bench.get("^TA125.TA"))}},
              "stocks": stocks_out, "updates": [{k: v for k, v in e.items() if k != "snippet"} for e in sorted(events + shown, key=lambda e: e["at"], reverse=True)], "forecasts": forecasts, "weights": weights, "model": model,
              "reactions": reactions, "lessons": trim_lessons(lessons), "adjust": ADJ,
              "search": search_info, "paper": paper_sum, "tuesday": tue_sum, "preopen": safe(preopen.summary, state.get("preopen"), state.get("study")), "reachLive": safe(ranges.score, forecasts), "endingLive": safe(nowcast.score, state.get("ending")), "war": began, "checkup": {k: (state.get("checkup") or {}).get(k) for k in ("at", "items")}, "ahead": safe(dates_ahead.rows, now, stocks_out, 21), "kpi": kpis[-60:], "research": state.get("research"), "study": state.get("study"),
              "backfill": {k: v for k, v in (state.get("backfill") or {}).items() if k != "queue"}}
    private = {"unexplained": unexplained[-60:], "learnedQueries": learned, "alerted": alerted,
               "lastDigest": state.get("lastDigest"), "seen": seen, "tgOffset": state.get("tgOffset", 0),
               "tgChat": TG["chat"],
               "silent": dict(SILENT), "modelUse": {k: v for k, v in sorted(dict(use_days, **{today_il: USE}).items())[-14:]}, "modelLimits": dict(LIMITS), "heOk": state.get("heOk") or [], "heSeen": state.get("heSeen") or [], "mended": ((state.get("mended") or []) + MENDED)[-60:], "judged": judged, "lookLater": look_later, "slips": state.get("slips") or [],
               "modelCalls": {today_il: BUDGET["used"]}, "calls": dict(CALLS, day=today_il), "llm": dict(LLM, day=quota_day(now)),
               "reactions": REACT, "scanN": scan_n, "bench": bench, "fund": fund,
               "newsPauseUntil": state.get("newsPauseUntil"), "sources": sources_state, "cik": state.get("cik"),
               "qstats": dict(sorted(qstats.items(), key=lambda kv: -kv[1][0])[:600]), "aiSearch": ai_terms,
               "engines": eng, "lags": state.get("lags"), "adjust": ADJ, "adjustVotes": ADJ_VOTES, "adjV": 2,
               "reddit": state.get("reddit"), "earn": state.get("earn"), "weeklySent": state.get("weeklySent"),
               "weeklyText": state.get("weeklyText"), "tgBot": state.get("tgBot"), "lastAlert": state.get("lastAlert"),
               "push": state.get("push") or [], "lastPush": state.get("lastPush"),
               "toldStories": state.get("toldStories"), "paper": paper_state, "paperAvoid": avoid, "tuesday": tue, "fx": fx,
               "bars": seen_bars, "divs": {k: v for k, v in known_divs.items() if k in stocks_by_id},
               "divLog": {k: v for k, v in div_log.items() if v and k in stocks_by_id}, "judgeV": state.get("judgeV"), "memV": state.get("memV"), "retoldV": RETOLD_V, "clockV": CLOCK_V, "roomV": ROOM_V, "alertV": 2,
               "waiting": state.get("waiting") or [],
               "quiet": state.get("quiet"), "held": held, "toldLog": told_log, "sharp": sharp_log, "unsent": unsent,
               "future": future, "filedAt": state.get("filedAt"), "halts": state.get("halts") or {}, "preopen": state.get("preopen"), "marks": state.get("marks") or [],
               "outside": {k: v for k, v in outs.items() if k in stocks_by_id},
               "outsideLog": {k: v for k, v in out_log.items() if k in stocks_by_id},
               "kpi": kpis, "research": state.get("research"), "study": state.get("study"), "dual": dual, "ending": state.get("ending"),
               "backfill": state.get("backfill"), "more": state.get("more"), "slowScans": state.get("slowScans") or [], "newsFrom": state.get("newsFrom"),
               "checkup": state.get("checkup"), "gaps": state.get("gaps") or [], "war": state.get("war")}
    # a refused key can only be fixed in GitHub's secrets, which a running job does not see: ask the loop
    # to hand over to a fresh run soon, so a corrected key takes effect within about 20 minutes
    flag = Path(os.environ.get("RESTART_FLAG", "/tmp/stock-watch-restart"))
    if LLM.get("badKey") or telegram_state().startswith("error"):
        flag.write_text("key problem")
    elif [r.get("n") for r in (state.get("slowScans") or [])[-2:]] == [scan_n - 1, scan_n]:
        flag.write_text("two slow scans in a row")       # the next run gets another machine, with another way to the sources
    elif flag.exists():
        flag.unlink()
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(research.to_json(public), encoding="utf-8")
    STATE.write_text(research.to_json(private), encoding="utf-8")
    result = dict(public, **private)
    # alerts: built by this scan, whether sent or held; held: waiting for the end of the quiet hours; night: released
    print(f"stocks={len(stocks_out)} new_events={len(new_events)} alerts={built} held={len(held)} night={len(night)} "
          f"telegram_sent={sent} unsent={len(unsent)} model_calls_today={BUDGET['used']}")
    return result, message


if __name__ == "__main__":
    run()
