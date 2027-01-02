"""The model's answers: reading JSON that was written with slips, and asking for JSON mode safely.
Nothing here touches the network."""
import json
import os
import sys
import time
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scanner"))
os.environ["GEMINI_API_KEY"] = "test-key"
import scan  # noqa: E402

P = scan.parse_model_json

# a clean answer, with or without a code fence, is read as it is
assert P('{"items":[{"i":0,"dir":1}]}') == ({"items": [{"i": 0, "dir": 1}]}, "")
assert P('```json\n{"items": [{"i": 0}]}\n```') == ({"items": [{"i": 0}]}, "")
assert P('Here you go:\n{"a": 1}\nThanks') == ({"a": 1}, "")

# a double quote inside Hebrew text: acronyms, a quoted name before a comma, before a colon
got, how = P('{"items":[{"i":0,"he":"ארה"ב הטילה מכס על שבבים","why":"מנכ"ל החברה אמר: "טוב", ואז עזב","dir":1}]}')
assert how == "mended" and got["items"][0]["he"] == 'ארה"ב הטילה מכס על שבבים', got
assert got["items"][0]["why"] == 'מנכ"ל החברה אמר: "טוב", ואז עזב' and got["items"][0]["dir"] == 1
got, how = P('{"items":[{"i":0,"why":"לפי "גלובס": החברה זכתה בחוזה","he":"דו"ח שנתי"}]}')
assert how == "mended" and got["items"][0]["why"] == 'לפי "גלובס": החברה זכתה בחוזה' and got["items"][0]["he"] == 'דו"ח שנתי'
# the last value of an object may end with a quoted word
got, how = P('{"items":[{"i":0,"he":"החברה קוראת לזה "מהפכה""}]}')
assert how == "mended" and got["items"][0]["he"] == 'החברה קוראת לזה "מהפכה"', got

# a plus sign, commas before closing brackets, Python's words, a raw line break in a string
got, how = P('{"items": [\n  {"i": 0, "dir": +1, "relevant": True, "effect": None, "effects": [1, 2,],\n   "why": "שורה\nשנייה",\n  },\n],}')
assert how == "mended" and got == {"items": [{"i": 0, "dir": 1, "relevant": True, "effect": None, "effects": [1, 2], "why": "שורה\nשנייה"}]}, got
# words that only look like Python's inside a string are left alone
assert P('{"a": "None of these, True story", "b": [1,]}')[0] == {"a": "None of these, True story", "b": [1]}

# one item beyond repair among three: the other two are kept
got, how = P('{"items":[{"i":0,"dir":1},{"i":1,"dir": ,"weight":2},{"i":2,"dir":-1,"he":"צה"ל הזמין"}]}')
assert how == "partial" and [x["i"] for x in got["items"]] == [0, 2] and got["items"][1]["he"] == 'צה"ל הזמין', got
# an answer cut off in the middle of the third item
got, how = P('```json\n{"items":[{"i":0,"dir":1,"effects":[{"s":"amd","d":1}]},{"i":1,"dir":0},{"i":2,"dir":1,"he":"חצי משפ')
assert how == "partial" and [x["i"] for x in got["items"]] == [0, 1] and got["items"][0]["effects"] == [{"s": "amd", "d": 1}], got

# nothing to read: the first error is the one reported
for bad in ("no json here", '{"digest": "טקסט "שבור" , ועוד'):
    try:
        P(bad)
        raise AssertionError("should not parse: " + bad)
    except ValueError:
        pass
# keys written without quotes, the way the answer of Dec 22 came: read whole, strings untouched
got, how = P('{"items":[{i:0,relevant:true,type:"legal",dir:-1,weight:3,why:"תביעה: החברה, לפי הדיווח, תשלם קנס",he:"קנס של 2 מיליון"}, {i: 1, relevant: false}]}')
assert how == "mended" and got["items"][0] == {"i": 0, "relevant": True, "type": "legal", "dir": -1, "weight": 3,
                                                "why": "תביעה: החברה, לפי הדיווח, תשלם קנס", "he": "קנס של 2 מיליון"}, got
assert got["items"][1] == {"i": 1, "relevant": False}
assert P('{"a": [true, false, null], "b": {"c": 1}}') == ({"a": [True, False, None], "b": {"c": 1}}, "")
print("answer parsing checks passed")


# ---- asking: JSON mode, and a model that refuses it ---------------------------------------
class R:
    def __init__(self, status, text):
        self.status_code, self.text = status, text

    def json(self):
        return json.loads(self.text)


def answer(content):
    return R(200, json.dumps({"choices": [{"message": {"content": content}}]}))


calls = []


def fake_post(url, timeout=0, headers=None, json=None, **kw):
    calls.append(json)
    if json["model"] == "old-model" and "response_format" in json:
        return R(400, '{"error": {"message": "JSON mode is not enabled for this model"}}')
    return answer('{"items":[{"i":0,"he":"ארה"ב","dir":+1}]}')


scan.requests.post = fake_post
scan.LLM.clear()
scan.LLM.update(provider="Gemini", fast=["old-model", "new-model"])
scan.BUDGET["used"] = 0
scan.CLOCK["start"] = time.monotonic()
got = scan.ask_model("fast", "system text", "user text")
assert got == {"items": [{"i": 0, "he": 'ארה"ב', "dir": 1}]}, got
assert len(calls) == 2 and "response_format" in calls[0] and "response_format" not in calls[1]
assert calls[0]["messages"][0]["content"].startswith("system text") and "ארה״ב" in calls[0]["messages"][0]["content"]
assert scan.LLM["fast"] == ["old-model", "new-model"], "a model that refuses JSON mode is kept, not dropped"
assert scan.LLM["plainJson"] == ["old-model"] and scan.LLM["mended"] == 1 and scan.BUDGET["used"] == 1
calls.clear()
scan.ask_model("fast", "s", "u")
assert len(calls) == 1 and "response_format" not in calls[0], "remembered: not asked for JSON mode again"
# a model that takes JSON mode is asked with it, once
scan.LLM.update(fast=["new-model"])
calls.clear()
assert scan.ask_model("fast", "s", "u")["items"][0]["dir"] == 1
assert len(calls) == 1 and calls[0]["response_format"] == {"type": "json_object"}
# a 400 about the key is not mistaken for a refusal of JSON mode
scan.requests.post = lambda url, **kw: R(400, '{"error": {"message": "API key not valid"}}')
scan.LLM.update(fast=["new-model"], plainJson=[])
scan.ask_model("fast", "s", "u")
assert scan.LLM["plainJson"] == []
print("asking checks passed")

# ---- an answer cut off by the length limit: what was whole is kept -----------------------------
assert P('{"queries": ["Claude AI", "Dario Amodei", "Claude Opus", "') == ({"queries": ["Claude AI", "Dario Amodei", "Claude Opus"]}, "partial")
assert P('{"text": "abc", "lines": ["one", "two", "thr') == ({"text": "abc", "lines": ["one", "two"]}, "partial")
assert P('{"a": {"b": 1, "c": [1, 2') == ({"a": {"b": 1, "c": [1]}}, "partial")
for bad in ('{"a": 1 "b": 2}', '{"a": [1 2]}'):          # broken, but not cut off: cutting it back is not the cure
    try:
        P(bad)
        raise AssertionError("should not parse: " + bad)
    except ValueError:
        pass
print("cut-off answer checks passed")

# ---- thinking models get room; an outage stops the asking; the day's ceiling holds -----------------
sent = []
def post_ok(url, timeout=0, headers=None, json=None, **kw):
    sent.append(json)
    return answer('{"queries": ["a"]}')
scan.requests.post = post_ok
scan.LLM.clear()
scan.LLM.update(provider="Gemini", fast=["lite-1"], strong=["flash-1"])
scan.BUDGET["used"] = 0
scan.OUTAGE["on"] = False
scan.ask_model("strong", "s", "u", max_tokens=500)
scan.ask_model("fast", "s", "u", max_tokens=500)
assert [p["max_tokens"] for p in sent] == [500 + scan.THINK_ROOM, 500], "the thinking counts against the limit, so it gets its own room"

sent.clear()
def post_busy(url, timeout=0, headers=None, json=None, **kw):
    sent.append(json["model"])
    return R(503, '[{"error": {"code": 503, "message": "This model is currently experiencing high demand.", "status": "UNAVAILABLE"}}]')
scan.requests.post = post_busy
scan.LLM.update(fast=["lite-1", "lite-2", "lite-3"])
assert scan.ask_model("fast", "s", "u") is None and sent == ["lite-1", "lite-2", "lite-3"] and scan.OUTAGE["on"]
assert scan.LLM["fast"] == ["lite-1", "lite-2", "lite-3"], "overloaded is not gone: the models stay for the next scan"
assert scan.ask_model("fast", "s", "u") is None and scan.ask_model("strong", "s", "u") is None and len(sent) == 3, "nobody asks again in this scan"
# one model answering is not an outage
scan.OUTAGE["on"] = False
sent.clear()
def post_mixed(url, timeout=0, headers=None, json=None, **kw):
    sent.append(json["model"])
    return post_busy(url, json=json) if json["model"] == "lite-1" else answer('{"ok": 1}')
scan.requests.post = post_mixed
assert scan.ask_model("fast", "s", "u") == {"ok": 1} and not scan.OUTAGE["on"]
# ... and for the rest of the scan the model that answered is asked first, the overloaded ones last
sent.clear()
assert scan.ask_model("fast", "s", "u") == {"ok": 1} and sent == ["lite-2"], sent
scan.BUSY.clear()                 # the next scan starts from the usual order again
sent.clear()
assert scan.ask_model("fast", "s", "u") == {"ok": 1} and sent[0] == "lite-1", sent
# no answer at all (a timeout) counts like "overloaded"
def post_dead(url, **kw):
    raise scan.requests.exceptions.ConnectTimeout("HTTPSConnectionPool(host='generativelanguage.googleapis.com')")
scan.requests.post = post_dead
assert scan.ask_model("fast", "s", "u") is None and scan.OUTAGE["on"]
# ... and is remembered over the scans: for half an hour the silent ones are asked last, and one that answers is no longer silent
assert sorted(scan.SILENT) == ["lite-1", "lite-2", "lite-3"], "an overloaded one answers at once, and is asked again in the next scan"
when = scan.parse_iso(scan.SILENT["lite-1"])
assert scan.still_silent(scan.SILENT, when + timedelta(minutes=29)) == scan.SILENT and scan.still_silent(scan.SILENT, when + timedelta(minutes=31)) == {} == scan.still_silent(None, when)
scan.OUTAGE["on"] = False
scan.BUSY.clear()
scan.SILENT.clear()
scan.SILENT["lite-1"] = "2027-01-02T05:17:42Z"
scan.BUSY.update(scan.SILENT)
sent.clear()
scan.requests.post = post_ok
assert scan.ask_model("fast", "s", "u") and [p["model"] for p in sent] == ["lite-2"] and "lite-1" in scan.SILENT, sent
scan.LLM.update(fast=["lite-1"])
assert scan.ask_model("fast", "s", "u") and [p["model"] for p in sent] == ["lite-2", "lite-1"] and not scan.SILENT, sent
scan.LLM.update(fast=["lite-1", "lite-2", "lite-3"])
# the free day of a model begins at midnight in California, and its list is made anew then
at = scan.parse_iso
assert scan.quota_day(at("2027-01-02T07:59:00Z")) == "2027-01-01" and scan.quota_day(at("2027-01-02T08:01:00Z")) == "2027-01-02" == scan.quota_day(at("2027-01-02T23:30:00Z"))
# the day's ceiling: nobody is asked past it
scan.OUTAGE["on"] = False
scan.requests.post = post_ok
sent.clear()
scan.BUDGET["used"] = scan.MODEL_DAILY_CAP
assert scan.ask_model("fast", "s", "u") is None and sent == []
scan.BUDGET["used"] = scan.MODEL_DAILY_CAP - 1
assert scan.ask_model("fast", "s", "u") == {"queries": ["a"]} and scan.BUDGET["used"] == scan.MODEL_DAILY_CAP
scan.BUDGET["used"] = 0
print("outage and ceiling checks passed")
