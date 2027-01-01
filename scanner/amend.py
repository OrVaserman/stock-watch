"""What the bot takes back, and what the owner tells it about its alerts.

An alert that went out may turn out to be an old story: a rule finds it a scan later, when more of the same outlet's articles
have come in, or a new rule does. Until Jan 2 2027 the headline was then marked on the page and nothing more, and the owner was
not told. Now he gets one message that says which alerts were old. They stay on the list of what he has heard: an old story is
old whoever tells it, and its next teller must not ring either. Only an alert he calls wrong leaves that list, for then the
true report may still come.

And he sees mistakes that no rule does. A reply to an alert with the word "ישן" (old) or "שגוי" (wrong) takes its headline
out of the forecast and the analyses; an outlet whose headlines he has twice called old rings only when another one tells the
same. "תרגום" (translation) says that the news is true and its Hebrew is not: it is written again, he gets the new wording, and
the reader of the headlines is shown from then on what he sent back.
"""
import re
from datetime import datetime, timedelta

BACK_HOURS = 30            # an alert older than this is not worth a message of its own any more
REPLY_HOURS = 24 * 7       # how far back an alert may be marked by its stock's name alone
MARK_DAYS, MARKS = 90, 2   # so many old stories of an outlet in so many days, and it needs a second voice
TRUSTED = 0.9              # but not one of the big ones: what was wrong there is how the bot read it
TAUGHT = 6                 # so many of the wordings he sent back are shown to the reader, each with the new one,
TAUGHT_HOURS = 12          # once he has had it for so long and has not sent that back too: of 37 such second tries 21 were better and 8 worse
KEEP = 200
WORDS = {"ישן": "old", "ישנה": "old", "old": "old", "שגוי": "wrong", "שגויה": "wrong", "טעות": "wrong", "wrong": "wrong",
         "תרגום": "he", "translation": "he"}
REPLY = "\n↩ "             # fetch_commands puts the text that was replied to after this

_at = lambda t: datetime.fromisoformat(str(t).replace("Z", "+00:00"))
_flat = lambda t: re.sub(r"[\s\u200e\u200f\u2066-\u2069]+", " ", str(t or "")).strip()


def standing(told):
    """The alerts that count as told: all but the ones he called wrong."""
    return [t for t in told or [] if not t.get("gone")]


def take_back(told, events, now_iso):
    """The alerts whose headline is marked old by now and of which that was not said yet: [(log entry, event)]. Marks the
    entries ("x": when it was said)."""
    past = {(e["stockId"], (e.get("title") or "")[:140]): e for e in events if e.get("past")}
    out = []
    for t in told or []:
        e = past.get((t["s"], t["t"]))
        if e and not t.get("x"):
            t["x"] = now_iso
            out.append((t, e))
    return out


def recent(pairs, now):
    """Those worth a message of its own: a false alert of last week is no news."""
    return [(t, e) for t, e in pairs if now - _at(t["at"]) <= timedelta(hours=BACK_HOURS)]


def message(pairs, names, esc, day):
    """One message for them all. day: how the day of an old story is written."""
    n = len(pairs)
    head = "התראה שנשלחה הייתה ידיעה ישנה שחזרה לכותרות" if n == 1 else f"{n} התראות שנשלחו היו ידיעות ישנות שחזרו לכותרות"
    lines = [f"• {esc(names.get(t['s'], t['s']))}: {esc((e.get('titleHe') or e['title'])[:160])} {day(e['past'])}" for t, e in pairs[:6]]
    more = [f"• ועוד {n - 6}"] if n > 6 else []
    return "\n".join([f"✏️ <b>תיקון</b>: {head}:", *lines, *more, "הן יצאו מהתחזית ומהניתוח." if n > 1 else "היא יצאה מהתחזית ומהניתוח."])


def parse(text):
    """("old", "wrong" or "he", the words after it, the message replied to) when the owner marks an alert, else None.
    Two such words ("תרגום שגוי", "טעות בתרגום") are about the Hebrew when one of them is."""
    said, _, reply = (text or "").partition(REPLY)
    parts, got = said.strip().strip(".!").split(), []
    while parts:
        w = parts[0].strip(",.!:").lower()
        v = WORDS.get(w) or (got and WORDS.get(w.removeprefix("ב")))
        if not v:
            break
        got.append(v)
        parts.pop(0)
    return ("he" if "he" in got else got[0], " ".join(parts), reply) if got else None


def which(told, events, reply, sid, now):
    """The alerts meant: those whose headline stands in the message replied to, or without a reply the last one on the named
    stock. [(log entry, event)]. sid: the stock named, if any."""
    by = {(e["stockId"], (e.get("title") or "")[:140]): e for e in events}
    rows = [(t, by.get((t["s"], t["t"]))) for t in told or [] if now - _at(t["at"]) <= timedelta(hours=REPLY_HOURS)]
    rows = [(t, e) for t, e in rows if e and (not sid or t["s"] == sid)]
    if reply:
        text = _flat(reply)
        return [(t, e) for t, e in rows if any(h and _flat(h) in text for h in (e.get("titleHe"), e.get("title")))]
    return rows[-1:] if sid else []


def restore(e):
    """A headline he called wrong is right after all: back to what it was (scan.mark_old_news kept that)."""
    was = e.pop("was", None) or {}
    for k in ("wrong", "past"):
        e.pop(k, None)
    for k, v in was.items():
        e.pop(k, None) if v is None else e.update({k: v})


def mark(pairs, verdict, marks, now_iso):
    """Mark their headlines, and write the marks down. Returns the marks to keep. One whose Hebrew alone is wrong is true news: it
    stays told, and an earlier "wrong" on it is taken back."""
    for t, e in pairs:
        if verdict == "he":
            e["redo"] = True
            if e.get("wrong"):
                restore(e)
                t.pop("x", None), t.pop("gone", None)
        else:
            t["x"] = now_iso
            e["undated" if verdict == "old" else "wrong"] = True
            if verdict == "wrong":
                t["gone"] = 1
        marks = [m for m in marks or [] if m["id"] != e["id"]] + [{"at": now_iso, "id": e["id"], "s": t["s"], "v": verdict, "source": e.get("source", ""), "title": e["title"][:140]}]
    return (marks or [])[-KEEP:]


def doubted(e, marks, now):
    """Has the owner called this outlet's headlines old often enough lately for it not to ring by itself? Only that word counts:
    what he calls wrong is as often the bot's own Hebrew. e: the headline at hand."""
    return bool(e.get("source")) and e.get("quality", 0) < TRUSTED and sum(
        m.get("source") == e["source"] and m.get("v") == "old" and now - _at(m["at"]) <= timedelta(days=MARK_DAYS) for m in marks or []) >= MARKS


def rewritten(marks, e, was):
    """Write down how a headline he sent back read before, and how it reads now."""
    for m in marks or []:
        if m["id"] == e["id"] and m["v"] == "he":
            m.update(was=was, he=e["titleHe"])


def taught(marks, now):
    """What the reader of the headlines is told of the wordings he sent back, or ""."""
    rows = [m for m in marks or [] if m.get("v") == "he" and m.get("he") and now - _at(m["at"]) >= timedelta(hours=TAUGHT_HOURS)][-TAUGHT:]
    return ("\nThe reader sent back these Hebrew headlines as wrong or unclear. Do not repeat such mistakes:\n"
            + "\n".join(f"- {m['title']} | sent back: {m['was']} | right: {m['he']}" for m in rows)) if rows else ""


def answer(pairs, verdict, marks, now, names):
    """What the bot says back. Nothing yet to a wording sent back: the new one follows in the same scan."""
    if not pairs:
        return ("לא מצאתי על איזו התראה מדובר. משיבים על ההתראה עצמה במילה \"ישן\", \"שגוי\" או \"תרגום\", או כותבים את המילה ואחריה את "
                "שם המניה, למשל: ישן AMD")
    if len(pairs) > 1:
        return ("בהודעה הזאת יש כמה התראות: " + ", ".join(dict.fromkeys(names.get(t["s"], t["s"]) for t, _ in pairs))
                + ". כדי לסמן אחת, משיבים על אותה הודעה עם המילה ואחריה שם המניה, למשל: ישן AMD")
    e = pairs[0][1]
    if verdict == "he":
        return ""
    text = f"תודה. הידיעה סומנה כ{'ישנה' if verdict == 'old' else 'שגויה'}: {e.get('titleHe') or e['title']}\nהיא לא נחשבת יותר בתחזית ובניתוח."
    if verdict == "wrong" and e.get("titleHe") != e["title"]:
        text += f"\nהכותרת המקורית: {e['title']}\nאם הידיעה נכונה ורק העברית לא, משיבים על ההתראה במילה \"תרגום\"."
    if verdict == "old" and doubted(e, marks, now):
        text += f"\nהאתר {e['source']} סומן כבר פעמיים, ולכן מעכשיו ידיעה שלו תצלצל רק אם עוד אתר מספר אותה."
    return text
