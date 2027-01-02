"""Which unread headlines wait for the reader, and that one which waited still rings once.
Run: python tests/test_queue.py"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["GEMINI_API_KEY"] = "test-key"            # a reader exists: the headlines may wait for it
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import scan  # noqa: E402

UTC = timezone.utc
iso = scan.iso
AT = datetime(2026, 12, 22, 19, 20, tzinfo=UTC)      # Tuesday 21:20 in Israel
STOCKS = {"nvda": {"id": "nvda", "name": "אנבידיה", "nameEn": "Nvidia", "match": ["nvidia"]},
          "ant": {"id": "ant", "name": "אנתרופיק", "nameEn": "Anthropic", "match": ["anthropic"]}}
PACE = {"n": 0}                                       # the calls the reader may have used by now
scan.classify_allowance = lambda now=None: PACE["n"]
asked, ANSWER = [], {}


def reader(kind, system, user, max_tokens=0, **k):
    """A stand-in for the model: it grades by ANSWER, title -> fields, and answers nothing when ANSWER is None."""
    if system != scan.CLASSIFY_SYSTEM or ANSWER.get("silent"):
        return None
    items = json.loads(user)
    asked.append([x["headline"] for x in items])
    scan.LLM["ok"] = datetime.now(UTC).isoformat(timespec="seconds")
    return {"items": [dict({"i": x["i"], "relevant": True, "type": "other", "dir": 0, "weight": 1, "he": "כותרת: " + x["headline"], "kind": "fact"},
                           **ANSWER.get(x["headline"], {})) for x in items]}


scan.ask_model = reader


def head(i, sid, title, source="Some Site", quality=0.6, rule=None, weight=1, found=AT, **k):
    return dict({"id": i, "stockId": sid, "title": title, "at": iso(found - timedelta(minutes=5)), "foundAt": iso(found), "source": source, "quality": quality,
                 "norule": rule is None, "rule": rule or "other", "weight": weight, "classifiedBy": "rules", "dir": 0, "important": False, "impact": "flat", "url": ""}, **k)


def start(minutes_silent=10, read=0):
    """The reader has used its calls for now, and answered last so many minutes ago."""
    asked.clear()
    ANSWER.clear()
    scan.READ_IDS.clear()
    scan.CALLS.clear()
    scan.LLM.clear()
    PACE["n"] = 0
    scan.BUDGET["used"] = 0
    scan.CALLS["read"] = read
    if minutes_silent is not None:
        scan.LLM["ok"] = (datetime.now(UTC) - timedelta(minutes=minutes_silent)).isoformat(timespec="seconds")


ids = lambda evs: sorted(e["id"] for e in evs)
WIRE = head("wire", "ant", "Anthropic AI agents lied, cheated more than company knew, independent evaluator says", "Reuters", 1.0)
KEYWORD = head("keyword", "nvda", "Nvidia signs supply agreement with ministry", rule="contract", weight=3)
PLAIN = head("plain", "nvda", "Fan art of the week")
COPY = head("copy", "nvda", "Nvidia chips discovered inside Iranian attack drones", rule="geopolitics", weight=3)
READ = dict(head("old", "nvda", "Nvidia chips discovered inside Iranian drones", found=AT - timedelta(hours=3)), classifiedBy="model")
STRONG = head("strong", "nvda", "Nvidia to acquire designer for $9 billion", rule="deal", weight=5, important=True)
all_ = lambda: [dict(e) for e in (WIRE, KEYWORD, PLAIN, COPY)]

# 1. Past its pace the reader reads nothing, and a new story waits for it whoever wrote it and whatever its keyword.
start()
kept, left, n = scan.read_with_queue(all_(), [], STOCKS, AT, known=[READ])
assert not asked and n["read"] == 0
assert ids(left) == ["keyword", "plain", "wire"], (ids(left), "the leading press and a keyword's match wait like any other")
assert ids(kept) == ["copy"], (ids(kept), "a copy of a story already read stays on its keyword")
# five minutes later there is a call: the best of what waited goes first, and how long it waited is written down
PACE["n"] = 1
ANSWER["Anthropic AI agents lied, cheated more than company knew, independent evaluator says"] = {"type": "legal", "dir": -1, "weight": 4}
kept, left2, n = scan.read_with_queue([], left, STOCKS, AT + timedelta(minutes=5), known=[READ])
assert len(asked) == 1 and left2 == [] and n == {"read": 3, "kept": 3, "lost": 0, "lostRep": 0}, (asked, n)
wire = next(e for e in kept if e["id"] == "wire")
assert wire["classifiedBy"] == "model" and wire["important"] and wire["weight"] == 4 and wire["lag"] == 5, wire
assert set(asked[0][:2]) == {bare for bare in (WIRE["title"], KEYWORD["title"])}, asked[0]
print("1 ok: a new story waits for the reader")

# 1b. An option's quote page that was queued before NOT_NEWS_RE knew it leaves the queue, and is no headline given up.
start()
page = head("page", "nvda", "NVDA Feb 2027 670.000 call (NVDA270219C00670000) interactive stock chart")
kept, left, n = scan.read_with_queue([], [page, dict(WIRE)], STOCKS, AT + timedelta(minutes=5))
assert kept == [] and ids(left) == ["wire"] and n["lost"] == n["lostRep"] == 0, (ids(left), n)
print("1b ok: quote pages do not wait")

# 2. While the reader answers they wait as long as it takes. When it has been silent for an hour, the keyword speaks.
start(minutes_silent=20)
kept, left, _ = scan.read_with_queue([], [dict(WIRE), dict(KEYWORD)], STOCKS, AT + timedelta(hours=3))
assert kept == [] and ids(left) == ["keyword", "wire"], "three hours in the queue, and the reader is at work"
start(minutes_silent=90, read=scan.READ_CAP)          # its calls for the day are used up
kept, left, _ = scan.read_with_queue([head("new", "ant", "Anthropic opens an office", "Reuters", 1.0, found=AT + timedelta(minutes=70))],
                                     [dict(WIRE), dict(KEYWORD)], STOCKS, AT + timedelta(minutes=70))
assert ids(kept) == ["keyword", "wire"] and ids(left) == ["new"] and all(e["classifiedBy"] == "rules" for e in kept), (ids(kept), ids(left))
start(minutes_silent=None, read=scan.READ_CAP)        # just after midnight nobody knows when it answered last
kept, left, _ = scan.read_with_queue([dict(WIRE)], [], STOCKS, AT)
assert kept == [] and ids(left) == ["wire"], "a headline of this minute does not leave the queue for that"
real_ready, scan.llm_ready = scan.llm_ready, lambda: False
start()
kept, left, _ = scan.read_with_queue(all_(), [], STOCKS, AT)
assert ids(kept) == ["copy", "keyword", "wire"] and left == [], "without a reader the keywords decide at once"
kept, left, _ = scan.read_with_queue([dict(STRONG)], [], STOCKS, AT)
assert ids(kept) == ["strong"] and left == [], "and what rings, rings"
scan.llm_ready = real_ready
print("2 ok: until the reader is gone for an hour")

# 2b. A headline that would ring on its keyword is read at once, past the pace. When no model answers it waits one scan.
start()
ANSWER[STRONG["title"]] = {"type": "deal", "dir": 1, "weight": 2}
kept, left, n = scan.read_with_queue(all_() + [dict(STRONG)], [], STOCKS, AT, known=[READ])
assert len(asked) == 1 and STRONG["title"] in asked[0] and n["read"] == 5 - (COPY["title"] not in asked[0]), (asked, n)
assert next(e for e in kept if e["id"] == "strong")["weight"] == 2 and not next(e for e in kept if e["id"] == "strong")["important"], "the reader's word, not the keyword's"
start()
asks, scan.ask_model = scan.ask_model, lambda *a, **k: asked.append("no answer") and None
kept, left, _ = scan.read_with_queue([dict(STRONG)], [], STOCKS, AT)
assert kept == [] and ids(left) == ["strong"] and asked == ["no answer"], (ids(kept), ids(left), asked)
kept, left2, _ = scan.read_with_queue([], left, STOCKS, AT + timedelta(minutes=5))
assert ids(kept) == ["strong"] and left2 == [] and kept[0]["classifiedBy"] == "rules" and kept[0]["important"] and len(asked) == 2, "tried twice, then it rings as it is"
scan.ask_model = asks
start(read=scan.READ_CAP)
kept, left, _ = scan.read_with_queue([dict(STRONG)], [], STOCKS, AT)
assert not asked and ids(left) == ["strong"], "the day's calls are used up: it is not asked ..."
kept, left, _ = scan.read_with_queue([], left, STOCKS, AT + timedelta(minutes=5))
assert ids(kept) == ["strong"], "... and rings with the next scan"
print("2b ok: what rings on its keyword is read first")

# What repeats a story: rare words in common, not any two; other sums are another story; the leading press is never marked.
rep = lambda title, *stored, **k: (scan.mark_repeats([dict(head("x", k.pop("sid", "nvda"), title), **k)],
                                                     [dict(head(f"s{i}", "nvda", t, found=AT - timedelta(hours=2)), classifiedBy="model") for i, t in enumerate(stored)] + OTHERS, STOCKS)[0]["rep"])
OTHERS = [dict(head(f"o{i}", "ant", t), classifiedBy="model") for i, t in enumerate(
    ["CEO says AI chips will be the next big thing", "AI chip makers slide", "Big Tech buys more AI chips next year", "AI chips and the year ahead", "Next year in AI", "Why AI chips matter"])]
drones = "Nvidia chips found in Iranian drones used to attack US forces"
assert rep("Nvidia chips found inside Iranian drones that attacked American forces, report says", drones) == 2
assert rep("Officials trace smuggled AI chips to a middleman in Dubai", drones) == 0
assert scan.same_story(scan.story_words({"stockId": "nvda", "title": "Nvidia CEO sees AI chips sales up next year"}, STOCKS),
                       scan.story_words({"stockId": "nvda", "title": "SpaceX to buy AI chips next year"}, STOCKS)), "the old rule took these two for one story"
assert rep("Nvidia CEO sees AI chips sales up next year", "SpaceX to buy AI chips next year") == 0
assert rep("SpaceX to buy Nvidia chips worth $250 billion in 2027", "SpaceX on track to buy $250B of Nvidia chips in 2027") == 2
assert rep("SpaceX to buy Nvidia chips worth $250 billion in 2027", "SpaceX on track to buy $40B of Nvidia chips in 2027") == 0, "another sum"
assert rep("Nvidia chips found inside Iranian drones that attacked American forces, report says", drones, quality=0.95) == 0
assert rep("שבבי אנבידיה נמצאו בכטבמים איראניים", "כטבמים איראניים עם שבבי אנבידיה נמצאו") == 2, "Hebrew, by its words as before"
two = [dict(head("a", "nvda", drones, quality=0.8)), dict(head("b", "nvda", "Iranian drones used Nvidia chips to attack US forces"))]
assert [e["rep"] for e in scan.mark_repeats(two, OTHERS, STOCKS)] == [0, 1], "of two unread, the lesser one repeats the better"
print("  repeats ok")

# 3. A feed read whole: what matches a keyword waits here, the rest is offered again by the feed itself.
start()
feed = [head("f1", "nvda", "Nvidia signs supply agreement with ministry", "Globes", rule="contract", weight=3, via="globes"),
        head("f2", "nvda", "Nvidia something", "Globes", via="globes")]
kept, left, _ = scan.read_with_queue([dict(e) for e in feed], [], STOCKS, AT, {"f1", "f2"})
assert kept == [] and ids(left) == ["f1"], (ids(kept), ids(left))
print("3 ok: feeds")

# 3b. What a call is made for, and what goes into it: new stories, once there are enough of them, with a few repeats.
def call(new=(), repeats=0, free=9, minutes=0, silent=10):
    """The headlines of each call made for these, found so many minutes ago."""
    start(silent)
    PACE["n"] = free
    news_ = [dict(e, foundAt=iso(AT - timedelta(minutes=minutes))) for e in new]
    old_ = [head(f"r{i}", "nvda", f"Nvidia chips found inside Iranian drones that attacked American forces, report {i}") for i in range(repeats)]
    known_ = [dict(head("k", "nvda", drones, found=AT - timedelta(hours=2)), classifiedBy="model")] + OTHERS
    out = scan.read_with_queue(news_ + old_, [], STOCKS, AT, known=known_)
    return [len(a) for a in asked], len(out[1])


plain = [head(f"p{i}", "nvda", f"Nvidia zeta{i} kappa{i} sigma{i}") for i in range(40)]
assert call(plain[:3]) == ([], 3), "three small ones of this minute wait for company"
assert call(plain[:8]) == ([8], 0) and call(plain[:3], minutes=10) == ([3], 0)
assert call(plain[:2] + [WIRE]) == ([3], 0) and call(plain[:1] + [KEYWORD]) == ([2], 0), "the leading press and a keyword do not wait"
assert call(plain[:8], repeats=9) == ([12], 5), "four repeats a call"
assert call(plain[:14], repeats=9) == ([16], 7) and call(plain[:20], repeats=9, minutes=10) == ([16, 8], 5)
assert call(plain[:20]) == ([16], 4), "the four left over are too few for a call of their own"
assert call(repeats=9) == ([], 9) and call(repeats=9, silent=50) == ([4], 5), "repeats alone are no reason for a call, unless it has been quiet"
assert call(plain[:8], free=0) == ([], 8) and call(plain[:40], minutes=10) == ([16, 16, 8], 0)
print("3b ok: what a call is made for")

# 3c. A refusal for the day names the limit: that is kept, and nothing else of the answer.
BODY = json.dumps([{"error": {"code": 429, "message": "You exceeded your current quota. * Quota exceeded for metric: x/generate_content_free_tier_requests, limit: 20, model: m1\nPlease retry in 7s.",
                              "status": "RESOURCE_EXHAUSTED", "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
                                  {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "5"},
                                  {"quotaMetric": "x", "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaDimensions": {"model": "m1"}, "quotaValue": "20"}]}]}}])
assert scan.quota_named(BODY) == (20, "GenerateRequestsPerDayPerProjectPerModel-FreeTier")
assert scan.quota_named("quota exceeded per day, limit: 500, model: m2") == (500, "") and scan.quota_named("per day") is None and scan.quota_named("[]") is None
print("3c ok: the limit a refusal names")

# ---- through whole scans -----------------------------------------------------------------------------------
tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.push_all = lambda state, blocks: True
scan.fetch_commands = lambda offset: []
scan.translate_he = lambda text: "תרגום: " + text
scan.fetch_fundamentals = lambda ticker: None
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
FEED = []
scan.extra_sources = lambda stocks, known, now, *a, **k: ([dict(e, foundAt=iso(now)) for e in FEED if e["id"] not in known], [], {}, {})
scan.fetch_halts = lambda: []
scan.reddit_posts = lambda terms: None
scan.fetch_sentiment = lambda sym: None
scan.fetch_outside = lambda ticker: []
scan.daily_thesis = lambda *a, **k: False
terms_of, scan.ai_search_terms = scan.ai_search_terms, lambda *a, **k: None
scan.second_look = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None
WATCHED = {s["id"]: s for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]}
NEWS = []
scan.fetch_news = lambda query, lang, *a, **k: [dict(n) for n in NEWS if n["q"] == query]


def bars(ticker):
    at = AT.replace(hour=14, minute=30)
    vals = [100.0]
    for i in range(40):
        vals.append(vals[-1] * (1.01 if i % 2 else 1 / 1.01))
    out = [(at - timedelta(days=len(vals) - 1 - i), v) for i, v in enumerate(vals)]
    return (out, "ILS") if ticker == "ILS=X" else ([(t, c * 100) for t, c in out], "ILA") if ticker.endswith(".TA") and ticker[0] != "^" else (out, "USD")


scan.fetch_prices = bars
story = lambda sid, title, at, source="Reuters": {"q": WATCHED[sid]["queries"][0], "title": title, "source": source, "url": f"https://example.com/{abs(hash(title))}", "at": at}
state = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))
updates = lambda: {e["title"]: e for e in json.loads(scan.DATA.read_text(encoding="utf-8"))["updates"]}


def fresh():
    start()
    now = datetime.now(UTC).isoformat(timespec="seconds")
    scan.STATE.write_text(json.dumps({"seen": ["earlier"], "toldLog": [], "quiet": None, "scanN": 1,
                                      "llm": {"day": AT.astimezone(scan.IL).date().isoformat(), "v": 2, "ok": now}}))
    if scan.DATA.exists():
        scan.DATA.unlink()
    for box in (sent, NEWS, FEED):
        box.clear()


# 4. A wire report found while the reader is past its pace rings at the next reading, once.
fresh()
title = "Anthropic AI agents lied, cheated more than company knew, independent evaluator says"
ANSWER[title] = {"type": "legal", "dir": -1, "weight": 4, "subject": 2}
NEWS[:] = [story("ant", title, AT - timedelta(minutes=10))]
scan.run(AT)
assert not sent and not asked and title not in updates() and [e["title"] for e in state()["waiting"]] == [title], (sent, asked, state()["waiting"])
PACE["n"] = 1
scan.run(AT + timedelta(minutes=5))
assert len(asked) == 1 and len(sent) == 1 and title in sent[0], (asked, sent)
row = updates()[title]
assert row["classifiedBy"] == "model" and row["important"] and row["lag"] == 5 and "noAlert" not in row and state()["waiting"] == [], row
PACE["n"] = 9
scan.run(AT + timedelta(minutes=10))
assert len(asked) == 1 and len(sent) == 1, "read once, told once"
archived = json.loads(scan.research.ARCHIVE.read_text(encoding="utf-8"))["events"] if scan.research.ARCHIVE.exists() else []
assert [e["lag"] for e in archived if e["title"] == title] == [5], archived
# a report that waited and turns out to repeat what has rung since does not ring again
second = "Anthropic agents hid evidence of cheating, evaluator METR says in report"
ANSWER[second] = {"type": "legal", "dir": -1, "weight": 4, "subject": 2, "again": 1}
PACE["n"] = 0
NEWS[:] = [story("ant", second, AT)]
scan.run(AT + timedelta(minutes=15))
PACE["n"] = 9
scan.run(AT + timedelta(minutes=20))
assert len(sent) == 1 and updates()[second]["noAlert"] == "again", (sent, updates()[second])
print("4 ok: it rings when it is read")

# 4b. What stays stored on its keyword: a copy is not read again; a headline that rang on its keyword is, an hour later.
fresh()
PACE["n"] = 0
lead, copy_, strong = ("NVIDIA chips found in Iranian drones used to attack US forces", "NVIDIA lawsuit: chips found in Iranian drones used to attack US forces",
                       "NVIDIA wins contract worth $2 billion with US agency")
s0 = state()
scan.STATE.write_text(json.dumps(dict(s0, scanN=2)))
NEWS[:] = [story("nvda", strong, AT - timedelta(minutes=3), "Small Blog")]
ANSWER["silent"] = 1                                  # no model answers, twice
scan.run(AT)
assert strong not in updates() and not sent, "it waits a scan for the reader"
scan.run(AT + timedelta(minutes=5))
ANSWER.clear()
row = updates()[strong]
assert row["classifiedBy"] == "rules" and row["important"] and len(sent) == 1 and strong in sent[0].replace("תרגום: ", ""), (row, sent)
PACE["n"] = 9
for k in range(2, 12):
    scan.run(AT + timedelta(minutes=5 * k))
assert not asked, "one headline is no reason for a call within the hour"
for k in range(12, 16):
    scan.run(AT + timedelta(minutes=5 * k))
assert asked == [[strong]] and updates()[strong]["classifiedBy"] == "model", (asked, updates()[strong])
assert len(sent) == 2 and "סיכום" in sent[1], "it rang once; the other message is the summary of 22:00"
kept = scan.refine_with_model([dict(head("c", "nvda", copy_, rule="legal", weight=3), rep=2)], STOCKS, 0)
assert kept[0]["copy"] == 1 and "rep" not in kept[0], kept
print("4b ok: what stays on its keyword")

# 5. A feed's headline that waits here is not taken from the feed a second time.
fresh()
NEWS[:] = []
FEED[:] = [dict(feed[0], stockId="nvda")]
scan.run(AT)                                          # the second scan of three: a narrow one
scan.run(AT + timedelta(minutes=5))
scan.run(AT + timedelta(minutes=10))
found = [(e["id"], e["foundAt"]) for e in state()["waiting"]]
scan.run(AT + timedelta(minutes=15))
scan.run(AT + timedelta(minutes=20))
scan.run(AT + timedelta(minutes=25))
assert found and [(e["id"], e["foundAt"]) for e in state()["waiting"]] == found and "f1" in state()["seen"], (found, state()["waiting"])
print("5 ok: a feed's headline waits once")

# 6. Search suggestions come a few a day, not for every stock on one day.
real_terms, due = scan.ai_search_terms, []
scan.ai_search_terms = lambda st, recent: due.append(st["id"]) or {"queries": [], "aliases": []}
fresh()
for k in range(15):
    scan.run(AT + timedelta(minutes=5 * k))
assert len(due) == len(set(due)) == scan.SUGGEST_DAILY, due
ask, scan.ask_model = scan.ask_model, lambda *a, **k: {"queries": ["Intel 18A"], "aliases": ["Lip-Bu Tan", "ai"], "he": HE}
INTC = {"id": "intc", "name": "Intel", "nameEn": "Intel Corporation", "match": ["intel"]}
for HE, want in (("אינטל", "אינטל"), ("אפל", None), ("Intel", None), ("", None), (None, None)):
    assert terms_of(INTC, []).get("he") == want, HE
HE = "אינטל"
assert terms_of(INTC, []) == {"queries": ["Intel 18A"], "aliases": ["Lip-Bu Tan"], "he": "אינטל"} and "he" not in terms_of(dict(INTC, match=["intel", "אינטל"]), [])
scan.ask_model = ask
print("6 ok: search suggestions")
print("all queue checks passed")
