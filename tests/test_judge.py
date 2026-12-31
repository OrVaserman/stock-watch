"""The second look at the headlines that would ring, reports of price moves, and what each model answered.
Run: python tests/test_judge.py"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import notify  # noqa: E402
import scan  # noqa: E402

tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent, silent, pushed, commands = [], [], [], []
TELEGRAM_UP = {"on": True}


def telegram(text):
    if not TELEGRAM_UP["on"]:
        return False
    (silent if scan.TG.get("silent") else sent).append(text)
    return True


scan.send_telegram = telegram
scan.push_all = lambda state, blocks: pushed.extend(blocks) or True
scan.fetch_commands = lambda offset: [commands.pop(0)] if commands else []
scan.translate_he = lambda text: "תרגום: " + text
scan.fetch_fundamentals = lambda ticker: None
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.reddit_posts = lambda terms: None
scan.fetch_sentiment = lambda sym: None
scan.ask_model = lambda *a, **k: None
scan.RECORD_DAILY = 10          # the record has a share of its own here, whether the look is live or not
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.fetch_outside = lambda ticker: []
scan.research.fetch_daily = lambda ticker: None
WATCH = json.loads(scan.WATCH.read_text(encoding="utf-8"))
BY = {s["id"]: s for s in WATCH["stocks"]}
UTC = timezone.utc
state = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))
public = lambda: json.loads(scan.DATA.read_text(encoding="utf-8"))


def fresh(**extra):
    """Start over: a bot that has run before, with nothing stored."""
    scan.STATE.write_text(json.dumps(dict({"seen": ["earlier"]}, **extra)))
    if scan.DATA.exists():
        scan.DATA.unlink()
    for box in (sent, silent, pushed, commands):
        box.clear()


def clear():
    for box in (sent, silent, pushed):
        box.clear()


MOVES = {}          # ticker -> the last sessions' moves in percent


def bars(day, moves):
    """Forty sessions swinging 1% either way, then one a move, the last on this day."""
    vals = [100.0]
    for i in range(40):
        vals.append(vals[-1] * (1.01 if i % 2 else 1 / 1.01))
    for m in moves:
        vals.append(vals[-1] * (1 + m / 100))
    at = day.replace(hour=14, minute=30)
    return [(at - timedelta(days=len(vals) - 1 - i), v) for i, v in enumerate(vals)]


DAY = {"at": datetime(2026, 12, 14, 19, 0, tzinfo=UTC)}


def prices(ticker):
    if ticker == "ILS=X":
        return bars(DAY["at"], (0.0,)), "ILS"
    got = bars(DAY["at"], MOVES.get(ticker, (0.1,)))
    return ([(t, c * 100) for t, c in got], "ILA") if ticker.endswith(".TA") and not ticker.startswith("^") else (got, "USD")


scan.fetch_prices = prices
NEWS = []


def news(query, lang, *a, **k):
    return [dict(n) for n in NEWS if n["q"] == query]


scan.fetch_news = news


def story(sid, title, at, source="Reuters"):
    return {"q": BY[sid]["queries"][0], "title": title, "source": source, "url": f"https://example.com/{abs(hash(title))}", "at": at}



AT = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)          # Tuesday 12:00 in Israel
iso = scan.iso
head = lambda **k: dict({"id": "x", "stockId": "nvda", "title": "Nvidia revenue doubles as AI demand surges", "rule": "earnings", "kind": "fact",
                         "dir": 1, "weight": 4, "at": iso(AT)}, **k)

# 1. A report of a price move is no alert of its own where the price is followed.
move = head(kind="move", rule="other", title="Nvidia shares jump 10% as Lutnick testifies")
assert notify.only_a_move(move, True) and not notify.only_a_move(move, False), "a private company has no price alerts"
assert not notify.only_a_move(dict(move, rule="statement"), True), "what a leader said is news, also when the price moved"
assert not notify.only_a_move(dict(move, kind="fact"), True)
# in one scan with a better source, it does not take the news of its own story down with it
real_refine = scan.refine_with_model


def reading(cands, stocks, granted=None, **k):
    kept = real_refine(cands, stocks, granted, **k)
    for e in kept:
        e["kind"] = "move" if "soars" in e["title"] else "fact"
    return kept


scan.refine_with_model = reading
up, deal = "NVIDIA soars after it wins contract worth $2 billion with US agency", "NVIDIA wins contract worth $2 billion with US agency"
fresh()
NEWS[:] = [story("nvda", up, AT - timedelta(minutes=20)), story("nvda", deal, AT - timedelta(minutes=30), "Small Blog")]
scan.run(AT)
rows = {e["title"]: e for e in public()["updates"] if e["stockId"] == "nvda"}
assert rows[up]["story"] == rows[deal]["story"] and rows[up]["quality"] > rows[deal]["quality"], rows
assert len(sent) == 1 and deal in sent[0].replace("תרגום: ", "") and rows[up]["noAlert"] == "move" and "noAlert" not in rows[deal], (sent, rows)
fresh()
NEWS[:] = [story("nvda", up, AT - timedelta(minutes=20))]
scan.run(AT)
assert not sent and [e["noAlert"] for e in public()["updates"] if e["stockId"] == "nvda"] == ["move"] and "toldLog" in state() and state()["toldLog"] == []
NEWS[:] = [story("nvda", deal, AT - timedelta(minutes=30), "Small Blog")]
scan.run(AT + timedelta(minutes=5))
assert len(sent) == 1, "the news itself, a scan later, still rings"
NEWS[:] = []
scan.refine_with_model = real_refine
print("1 ok: price moves")

# 1b. A headline that rang stays on the page after the memory has let it go, and takes no part in anything else
fresh()
room = scan.KEEP_NEWEST, scan.KEEP_PER_STOCK
scan.KEEP_NEWEST, scan.KEEP_PER_STOCK = 1, 1
NEWS[:] = [story("nvda", deal, AT - timedelta(minutes=30))]
scan.run(AT)
assert len(sent) == 1
late_ = "NVIDIA opens a second campus near the river"
NEWS[:] = [story("nvda", late_, AT + timedelta(minutes=3))]
for k in (5, 10, 15):
    scan.run(AT + timedelta(minutes=k))
    rows = {e["title"]: e.get("shown") for e in public()["updates"] if e["stockId"] == "nvda"}
    assert rows == {deal: 1, late_: None}, (k, rows)
assert len(sent) == 1 and [e["at"] for e in public()["updates"]] == sorted((e["at"] for e in public()["updates"]), reverse=True)
NEWS[:] = []
scan.run(AT + timedelta(days=scan.KEEP_RANG, minutes=5))
assert deal not in {e["title"] for e in public()["updates"]}, "after five days it goes"
scan.KEEP_NEWEST, scan.KEEP_PER_STOCK = room
print("1b ok: what rang stays on the page")

# 2. What the model is asked, and what its answer is taken for.
told = [{"s": "nvda", "t": "Nvidia credit rating cut by S&P over controls", "d": -1, "w": 4, "at": iso(AT - timedelta(hours=2))},
        {"s": "macro", "t": "House passes chip export bill 331-0", "d": 0, "w": 4, "at": iso(AT - timedelta(hours=1))},
        {"s": "amd", "t": "AMD opens a plant", "d": 1, "w": 4, "at": iso(AT - timedelta(hours=80))}]
items = [head(id="a", title="S&P Downgrades Nvidia to AA- - Reuters", source="Reuters"), head(id="b", title="Nvidia rating lowered by S&P"),
         head(id="c", title="China threatens countermeasures", stockId="macro"), head(id="d", title="Are chip stocks a buy?"), head(id="e", title="No answer for this one")]
asked = []


def answer(got):
    def model(kind, system, user, max_tokens=0, **k):
        if system != scan.JUDGE_SYSTEM:
            return None
        asked.append(json.loads(user))
        return got
    scan.ask_model = model


scan.CALLS.clear()
answer({"items": [{"i": 0, "same": 2, "of": -1, "news": 1}, {"i": 1, "same": 0, "of": 0, "news": 1}, {"i": 2, "same": 0, "of": 3, "news": 1},
                  {"i": 3, "same": 99, "of": None, "news": 0}, {"i": "?"}, {"i": 17, "same": 1}]})
got = scan.second_look(items, told, {"nvda": "Nvidia"}, AT)
assert [t["headline"] for t in asked[0]["told"]] == ["House passes chip export bill 331-0", "Nvidia credit rating cut by S&P over controls"], asked    # newest first, three days back
assert asked[0]["told"][0] == {"n": 1, "when": "15.12 11:00", "about": "general news", "headline": "House passes chip export bill 331-0"}
assert asked[0]["items"][0] == {"i": 0, "about": "Nvidia", "headline": "S&P Downgrades Nvidia to AA-"} and asked[0]["items"][2]["about"] == "general news"
assert got["a"] == {"same": "Nvidia credit rating cut by S&P over controls", "of": "", "ofId": "", "news": 1}
assert got["b"] == {"same": "", "of": items[0]["title"], "ofId": "a", "news": 1} and got["c"]["of"] == "", "a later headline is not what an earlier one repeats"
assert got["d"] == {"same": "", "of": "", "ofId": "", "news": 0} and "e" not in got and scan.CALLS["judge"] == 1
il = lambda h, m=0: datetime(2026, 12, 15, h, m, tzinfo=scan.IL)
allowed = lambda t: next(n for n in range(99) if scan.CALLS.update(judge=n) or scan.second_look(items, told, {}, t) is None)
assert allowed(il(0)) == scan.JUDGE_START == 8 and allowed(il(12)) == 13 and allowed(il(16, 30)) == 17 and allowed(il(23, 59)) == 24, [allowed(il(*h)) for h in ((0,), (12,), (16, 30), (23, 59))]
scan.CALLS.clear()
n = len(asked)
scan.BUSY.add("m1")
assert scan.second_look(items, told, {}, AT) and len(asked) == n + 1, "one busy model is no reason not to ask"
scan.BUSY.clear()
scan.CALLS.clear()
scan.OUTAGE["on"] = True
assert scan.second_look(items, told, {}, AT) is None
scan.OUTAGE["on"] = False
scan.CLOCK["start"] = scan.time.monotonic() - scan.MODEL_SECONDS * 0.6
assert scan.second_look(items, told, {}, AT, record=True) is None and len(asked) == n + 1, "a slow hour: nobody waits for a record"
answer({"items": [{"i": 0, "same": 0, "of": -1, "news": 1}]})
assert scan.second_look(items, told, {}, AT) and len(asked) == n + 2, "what is about to ring is still asked about ..."
scan.CLOCK["start"] = scan.time.monotonic() - scan.MODEL_SECONDS * 0.8
assert scan.second_look(items, told, {}, AT) is None and len(asked) == n + 2, "... until the scan has no time left"
scan.CLOCK["start"] = 0
scan.CALLS.clear()
scan.CALLS["record"] = scan.CALLS["judge"] = scan.RECORD_DAILY
late_day = datetime(2026, 12, 15, 21, 0, tzinfo=scan.IL)
assert scan.second_look(items, told, {}, late_day, record=True) is None and scan.second_look(items, told, {}, late_day), "the record has a small share of its own"
assert scan.CALLS["judge"] == scan.RECORD_DAILY + 1 and scan.CALLS["record"] == scan.RECORD_DAILY
scan.CALLS.clear()
answer(None)
assert scan.second_look(items, told, {}, AT) is None and "judge" not in scan.CALLS and scan.second_look([], told, {}, AT) is None
v = lambda same="", of="", news=1, sure=1: {"same": same, "of": "", "ofId": of, "news": news, "sure": sure}
assert scan.verdict(None, "a", set()) == "" and scan.verdict({}, "a", set()) == "", "without an answer it rings"
assert scan.verdict({"a": v()}, "a", set()) == "" and scan.verdict({"a": v(news=0)}, "a", set()) == "", "that nothing happened does not silence"
assert scan.verdict({"a": v("House passes bill")}, "a", set()) == "again" and scan.verdict({"a": v("House passes bill", sure=0)}, "a", set()) == "", "the words do not bear it out"
assert scan.verdict({"b": v(of="a")}, "b", {"a"}) == "again" and scan.verdict({"b": v(of="a")}, "b", set()) == "", "the one it repeats did not ring"
print("2 ok: the question and the answer")

# 2c. The words' say in it, on what the model answered in the exam of Dec 24
even = lambda w: 1.0
says = lambda new, old, names=(): notify.borne_out(new, old, set(names), even)
ant = {"anthropic", "claude"}
assert says("Trump warns AI chip export curbs risk trade war", "Trump Says Bill Restricting Chip Exports to China Will Likely Cause Trade War")
assert says("Anthropic seeks US$17 billion debt deal to buy Nvidia chips", "Anthropic in talks for $17 billion financing to buy Nvidia chips", ant)
assert not says("Anthropic Secures $17 Billion Loan Exclusively for NVIDIA Chip Purchases", "Anthropic in talks for $17 billion financing to buy Nvidia chips", ant), "the next step"
assert not says("Anthropic Restricts Claude's AI Research Capabilities Over Fears Of Uncontrolled Development",
                "Anthropic CEO Says Mythos Could Have 'Crushed' AI Rivals, but Safety Concerns Kept It Off the Market", ant), "two different things"
assert not says("Elbit wins $900 million order for missiles", "Elbit wins $235 million order for missiles", {"elbit"}), "another sum"
assert not says("גרמניה תרכוש מאלביט טילים", "Germany approves missile deal with Elbit", {"elbit"}) and not says("", "", ()), "it reads English only"
cut = "Nvidia credit rating cut by S&P over controls"
down = head(id="a", title="S&P Downgrades Nvidia to AA- - Reuters", source="Reuters", weight=4)
for w_, sure in ((4, 1), (5, 1), (3, 0)):                       # the alert it names must have been at least as weighty
    row = scan.borne({"a": v(cut, sure=5), "b": v(sure=5)}, [down, head(id="b"), head(id="c")], BY, even, [{"s": "nvda", "t": cut, "w": w_, "at": iso(AT)}])
    assert (row["a"]["sure"], row["b"]["sure"]) == (sure, 0) and "c" not in row, (w_, row)
assert scan.borne(None, [down], BY, even, []) is None
two = scan.borne({"d": dict(v(of="a"), of="S&P Downgrades Nvidia to AA-")}, [down, head(id="d", title="Nvidia rating cut to AA- by S&P", weight=4)], BY, even, [])
assert two["d"]["sure"] == 1 and scan.borne(two, [dict(down, weight=3), head(id="d", title="Nvidia rating cut to AA- by S&P", weight=4)], BY, even, [])["d"]["sure"] == 0
print("2c ok: the words bear it out")

# 3. Through a scan: the answer is written down beside what was done, after the message went out, and changes nothing.
fresh()
asked.clear()
real_look, order = scan.second_look, []
scan.second_look = lambda items, log, names, now, **k: order.append((len(sent), [e["title"] for e in items], [t["t"] for t in log], names["nvda"])) or real_look(items, log, names, now, **k)
scan.LOOK_LIVE = False                                 # switched off it only keeps a record
answer({"items": [{"i": 0, "same": 0, "of": -1, "news": 1}]})
first = "NVIDIA wins contract worth $2 billion with US agency"
NEWS[:] = [story("nvda", first, AT - timedelta(minutes=30))]
scan.run(AT)
assert len(sent) == 1 and order == [(1, [first], [], BY["nvda"]["nameEn"])], (sent, order)
row = state()["judged"][0]
assert row["t"] == first and row["live"] == "" and row["same"] == "" and row["news"] == 1 and state()["calls"]["judge"] == 1, row
clear()
answer({"items": [{"i": 0, "same": 1, "of": -1, "news": 0}]})
NEWS[:] = [story("amd", "AMD wins contract worth $3 billion with cloud provider", AT), story("amd", "AMD acquires chip designer in $9 billion deal", AT - timedelta(hours=45))]
scan.run(AT + timedelta(minutes=5))
assert len(sent) == 1 and "AMD" in sent[0], sent                       # "same", says the model: it rings all the same for now
assert order[-1][1] == ["AMD wins contract worth $3 billion with cloud provider"] and order[-1][2] == [first], order    # the old one is not asked about
rows = state()["judged"]
assert len(rows) == 2 and rows[1]["same"] == first and rows[1]["news"] == 0 and rows[1]["s"] == "amd", rows
clear()
answer(None)
NEWS[:] = [story("nvda", "NVIDIA to acquire chip designer in $9 billion deal", AT + timedelta(minutes=8))]
scan.run(AT + timedelta(minutes=10))
later = "NVIDIA to acquire chip designer in $9 billion deal"
assert len(sent) == 1 and len(state()["judged"]) == 2 and [b["at"] for b in state()["lookLater"]] == [iso(AT + timedelta(minutes=10))], "no answer: the alert went out, and the headline waits"
clear()
NEWS[:] = [story("ktos", "Kratos wins contract worth $7 billion with US Navy", AT + timedelta(minutes=12))]
answer({"items": [{"i": 0, "same": 2, "of": -1, "news": 1}]})
scan.run(AT + timedelta(minutes=15))                                   # two scans' headlines, two questions, each with what was told before its own scan
assert [o[1] for o in order[-2:]] == [[later], ["Kratos wins contract worth $7 billion with US Navy"]], order[-2:]
assert later not in order[-2][2] and order[-1][2][-1] == later and len(order[-1][2]) == len(order[-2][2]) + 1, order[-2:]
rows = state()["judged"]
assert len(rows) == 4 and rows[2]["at"] == iso(AT + timedelta(minutes=10)) and rows[2]["same"] == first and state()["lookLater"] == [], rows
assert "Kratos" in sent[0] and len(sent) == 1
NEWS[:] = []
n = len(order)
scan.run(AT + timedelta(minutes=20))
assert len(order) == n, "nothing new that matters: nobody is asked"
s = state()
s["lookLater"] = [{"at": iso(AT - timedelta(hours=13)), "items": [{"id": "z", "stockId": "nvda", "title": "Old", "source": "", "weight": 4, "live": ""}]}]
scan.STATE.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
scan.run(AT + timedelta(minutes=25))
assert len(order) == n and state()["lookLater"] == [] and len(state()["judged"]) == 4, "half a day later it is not worth asking any more"
scan.second_look = real_look
print("3 ok: a record beside the alerts")

# 3b. Switched on, the answer comes before the message and decides: a repeat does not ring, and silence means it does.
fresh()
asked.clear()
scan.LOOK_LIVE = True
real_words, notify.borne_out = notify.borne_out, lambda *a: True         # their own checks are above
tells = {}                                             # headline -> its answer


def judge(kind, system, user, max_tokens=0, **k):
    if system != scan.JUDGE_SYSTEM:
        return None
    q = json.loads(user)
    asked.append((len(sent), [x["headline"] for x in q["items"]], [t["headline"] for t in q["told"]]))
    return {"items": [dict({"i": x["i"], "same": 0, "of": -1, "news": 1}, **tells.get(x["headline"], {})) for x in q["items"]]}


scan.ask_model = judge
nvda2, amd9, ktos7 = "NVIDIA wins contract worth $2 billion with US agency", "AMD to acquire chip designer in $9 billion deal", "Kratos wins contract worth $7 billion with US Navy"
NEWS[:] = [story("nvda", nvda2, AT - timedelta(minutes=30)), story("amd", amd9, AT - timedelta(minutes=20)), story("ktos", ktos7, AT - timedelta(minutes=10))]
tells[amd9] = {"news": 0}
scan.run(AT)
assert len(asked) == 1 and asked[0][0] == 0 and sorted(asked[0][1]) == sorted([nvda2, amd9, ktos7]) and asked[0][2] == [], asked      # one question, before anything went out
assert all(t in "".join(sent) for t in (nvda2, ktos7, amd9)), sent
rows = {r["t"]: r for r in state()["judged"]}
assert [rows[t]["live"] for t in (nvda2, amd9, ktos7)] == ["rang"] * 3 and rows[amd9]["news"] == 0 and state()["lookLater"] == [] and state()["calls"]["judge"] == 1, rows
clear()
other, again_ = "AMD wins contract worth $4 billion with cloud provider", "US agency picks NVIDIA in contract worth billions"
tells.update({other: {"same": 1}, again_: {"same": 2, "news": 0}})
NEWS[:] = [story("amd", other, AT)]
scan.run(AT + timedelta(minutes=5))
assert sent == [] and sorted(asked[-1][2]) == sorted([ktos7, nvda2, amd9]), (sent, asked[-1])
assert state()["judged"][-1]["live"] == "again" and state()["judged"][-1]["sure"] == 1
events_ = public()["updates"]
assert {e["title"]: e.get("noAlert") for e in events_}[other] == "again"
said = "\n".join(scan.held_lines(events_, public()["stocks"]))
assert "נמצאו ולא נשלחו" in said and other in said and nvda2 not in said and said.count("•") == 1, said
assert scan.again_line(events_, []) == [], "named, so not counted among the repeats as well"
NEWS[:] = []
scan.run(AT + timedelta(minutes=6))
# two reports of one event in one scan: the first rings
clear()
a5, b5 = "Palantir wins contract worth $5 billion with US Army", "Karman wins contract worth $6 billion with US Army"
tells.update({b5: {"of": 0}})
NEWS[:] = [story("pltr", a5, AT + timedelta(minutes=8)), story("krmn", b5, AT + timedelta(minutes=8), )]
scan.run(AT + timedelta(minutes=10))
assert len(asked[-1][1]) == 2 and a5 in "".join(sent) and b5 not in "".join(sent), (sent, asked[-1])
# no answer: everything rings, and is looked at later for the record
clear()
scan.ask_model = lambda *a, **k: None
late = "NVIDIA to acquire chip designer in $9 billion deal"
NEWS[:] = [story("nvda", late, AT + timedelta(minutes=13))]
scan.run(AT + timedelta(minutes=15))
assert len(sent) == 1 and [[x["title"] for x in b["items"]] for b in state()["lookLater"]] == [[late]], (sent, state()["lookLater"])
# the model says a repeat and the words do not: it rings
clear()
notify.borne_out = lambda *a: False
scan.ask_model = judge
odd = "Elbit wins contract worth $8 billion with US Air Force"
tells[odd] = {"same": 1}
NEWS[:] = [story("eslt", odd, AT + timedelta(minutes=18))]
scan.run(AT + timedelta(minutes=20))
assert odd in "".join(sent) and [r["sure"] for r in state()["judged"] if r["t"] == odd] == [0], (sent, state()["judged"][-1])
notify.borne_out = lambda *a: True
scan.LOOK_LIVE = False
print("3b ok: it decides when it is switched on")

# 3c. The Hebrew of an alert against its English: a record of what the model would correct, and what may never take its place.
nv = {"id": "nvda", "name": "אנבידיה", "nameEn": "Nvidia", "match": ["nvidia"]}
vows = head(id="v", stockId="macro", title="China vows resolute countermeasures if US chip bill passes 331-0", titleHe="סין מאיצה תגובות נגד נחרצות אם החוק יעבור ב-331-0")
assert scan.proof_fits(vows, "סין מבטיחה צעדי נגד נחרצים אם חוק השבבים יעבור", {})
for new_, why in (("China vows countermeasures", "not Hebrew"), (vows["titleHe"], "the same"), ("סין מבטיחה צעדי נגד אם החוק יעבור ב-332-0", "another count"),
                  ("סין", "no headline"), ("סין מבטיחה תגובות שצקמנטיות נגד החוק", "a word that does not exist")):
    assert not scan.proof_fits(vows, new_, {}), why
assert not scan.proof_fits(head(title="Nvidia shares jump", titleHe="מניות אנבידיה קופצות"), "מניות אינטל קופצות בחדות", nv), "another firm"
proofs = []


def reads(got):
    def model(kind, system, user, max_tokens=0, **k):
        if system != scan.PROOF_SYSTEM:
            return None
        proofs.append(json.loads(user))
        scan.BUDGET["used"] += 1
        scan.LLM["ok"] = "now"
        return got(proofs[-1]) if callable(got) else got
    return model


scan.ask_model = reads({"items": [{"i": 0, "ok": 0, "he": "סין מבטיחה צעדי נגד נחרצים אם חוק השבבים יעבור"}, {"i": 1, "ok": 1}, {"i": 1, "ok": 0, "he": "פעמיים"}, {"i": 7, "ok": 0}, {"ok": 1}, {"i": "?"}]})
rows = scan.proofread([vows, head(id="he", title="אנבידיה זכתה בחוזה", titleHe="אנבידיה זכתה בחוזה"), head(id="ok", titleHe="הכנסות אנבידיה הוכפלו"), head(id="none")], {"nvda": nv}, AT)
assert [(r["id"], r["ok"], r.get("fits")) for r in rows] == [("v", 0, 1), ("ok", 1, None)], rows
assert [x["company"] for x in proofs[0]] == ["general news", "Nvidia"] and proofs[0][0]["en"] == vows["title"], "a Hebrew headline has no translation to check"
assert scan.proofread([head(id="none")], {}, AT) == [] and len(proofs) == 1
scan.ask_model = reads(None)
assert scan.proofread([vows], {}, AT) is None
# what rang is checked after the messages are out, within the day's share
scan.ask_model, scan.OUTAGE["on"], scan.CLOCK["start"] = reads(lambda q: {"items": [{"i": x["i"], "ok": 1} for x in q]}), False, 0.0
scan.CALLS.clear(); scan.BUDGET["used"] = 10; proofs.clear()
book = {}
day = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
scan.proof_step(book, [vows], [vows], [], {}, day)
assert len(book["proofs"]) == 1 and "test" not in book["proofs"][0] and scan.CALLS["proof"] == 1 and book["proofTest"] is None and scan.BUDGET["used"] == 11, book
scan.CALLS["proof"] = scan.PROOF_DAILY
scan.proof_step(book, [vows], [vows], [], {}, day)
assert len(proofs) == 1 and len(book["proofs"]) == 1, "its share of the day is used up"
# at night, once, the alerts of the last days: eight at a time, two calls a scan, outside the day's calls
many = [head(id=f"m{i}", title=f"Nvidia opens lab number {i}", titleHe=f"אנבידיה פותחת מעבדה מספר {i}") for i in range(19)]
log = [{"s": "nvda", "t": e["title"], "at": iso(AT)} for e in many] + [{"s": "nvda", "t": "gone from the site", "at": iso(AT)}, {"s": "macro", "t": vows["title"][:140], "at": iso(AT)}]
night = datetime(2026, 12, 15, 23, 0, tzinfo=UTC)        # one in the morning in Israel
scan.LLM["ok"], scan.BUDGET["used"] = "before", 3
scan.proof_step(book, [], many + [vows], log, {"nvda": nv}, night)
assert len(book["proofs"]) == 17 and all(r["test"] for r in book["proofs"][1:]) and len(book["proofTest"]) == 3, (len(book["proofs"]), book["proofTest"])
assert scan.BUDGET["used"] == 3 and scan.LLM["ok"] == "before" and book["proofs"][1]["id"] == "m18", "the newest first; the day's calls are not touched"
scan.proof_step(book, [], many + [vows], log, {"nvda": nv}, night)
assert book["proofTest"] == [] and len(book["proofs"]) == 20
n = len(proofs)
scan.proof_step(book, [], many + [vows], log, {"nvda": nv}, night)
assert len(proofs) == n and book["proofTest"] == [], "once"
scan.ask_model = reads(None)
half = {"proofTest": ["m1", "m2"]}
scan.proof_step(half, [], many, log, {}, night)
assert half["proofTest"] == ["m1", "m2"] and half["proofs"] == [], "no answer: the same ones next time"
scan.ask_model = lambda *a, **k: None
scan.CALLS.clear(); scan.LLM.clear()
print("3c ok: the Hebrew of the alerts")

# 4. The day's budget: the second look has its own share, which the reader does not pay for.
scan.BUDGET["used"] = 60
scan.CALLS.clear()
scan.CALLS.update(read=20, backfill=5, judge=25)
assert scan.READ_CAP == 100 and scan.read_cap() == 100, (scan.READ_CAP, scan.read_cap())      # ten for the others, 25 for the second look
scan.BUDGET["used"] = 60 + 27
assert scan.read_cap() == 100, scan.read_cap()         # 37 for the others, their busiest day so far (Dec 22)
scan.BUDGET["used"] = 60 + 40
assert scan.read_cap() == 97, scan.read_cap()          # beyond their 52 with the alerts' Hebrew, and the last five, it comes off the reader
scan.CALLS.clear()
scan.BUDGET["used"] = 0
print("4 ok: the budget")

# 5. What each model answered and refused is counted by day, and a used-up allowance leaves a line in the log.
import contextlib  # noqa: E402
import importlib  # noqa: E402
import io  # noqa: E402
import requests  # noqa: E402


class R:
    def __init__(self, status, text):
        self.status_code, self.text = status, text

    def json(self):
        return json.loads(self.text)


ok = R(200, json.dumps({"choices": [{"message": {"content": '{"a": 1}'}}]}))
real_ask = importlib.util.spec_from_file_location("scan2", scan.__file__)
fresh_scan = importlib.util.module_from_spec(real_ask)
real_ask.loader.exec_module(fresh_scan)
os.environ["GEMINI_API_KEY"] = "test-key"
plan = {"m1": [R(429, "Quota exceeded: requests per day"), ok], "m2": [R(503, "overloaded")], "m3": [ok]}
real_post, requests.post = requests.post, lambda url, json=None, **k: plan[json["model"]].pop(0)
fresh_scan.LLM.update(provider="Gemini", fast=["m1", "m2", "m3"])
fresh_scan.CLOCK["start"] = 0
out = io.StringIO()
with contextlib.redirect_stdout(out):
    assert fresh_scan.ask_model("fast", "s", "u") == {"a": 1}
assert fresh_scan.USE == {"m1": [0, 0, 1, 0], "m2": [0, 1, 0, 0], "m3": [1, 0, 0, 0]}
tour = []
requests.post = lambda url, json=None, **k: tour.append(json["model"]) or R(503, "overloaded")
fresh_scan.BUSY.clear()
with contextlib.redirect_stdout(out):
    assert fresh_scan.ask_model("fast", "s", "u", models=1) is None and tour == ["m2"], "one is asked, not all"
fresh_scan.USE["m2"][1] -= 1
requests.post = real_post
os.environ.pop("GEMINI_API_KEY")
assert fresh_scan.USE == {"m1": [0, 0, 1, 0], "m2": [0, 1, 0, 0], "m3": [1, 0, 0, 0]} and fresh_scan.LLM["fast"] == ["m2", "m3"], (fresh_scan.USE, fresh_scan.LLM)
assert "m1: the day's free allowance is used up" in out.getvalue() and "test-key" not in out.getvalue(), out.getvalue()
fresh(modelUse={"2026-12-14": {"m1": [9, 0, 0, 0]}, "2026-12-15": {"m1": [3, 1, 0, 0]}})
scan.run(AT + timedelta(minutes=20))
assert state()["modelUse"] == {"2026-12-14": {"m1": [9, 0, 0, 0]}, "2026-12-15": {"m1": [3, 1, 0, 0]}}, state()["modelUse"]       # the day goes on
scan.run(AT + timedelta(days=1))
assert state()["modelUse"]["2026-12-16"] == {} and state()["modelUse"]["2026-12-15"] == {"m1": [3, 1, 0, 0]}, state()["modelUse"]
print("5 ok: every model's day is counted")
print("ALL OK")
