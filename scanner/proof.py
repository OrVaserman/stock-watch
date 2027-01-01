"""Is the Hebrew that the owner reads right?

The model is asked which words of a text are wrong and what belongs in their place, and swap() puts that in. It may not
write the text anew. The first version of this check (Dec 31, 2026) did: of its 37 corrections of alerts, read by hand on
Jan 1, 21 were better than what had been sent and 8 were worse, and some of these made a right headline wrong: a sum raised
became a company's value, an analyst became its chief, a question became a fact.

headlines(): a translated headline against its English. First the Hebrew is put back into English, word for word, which
shows what it really says; then its wrong words are named; and the old and the corrected headline are shown to the model
once more, without telling which is which, to choose the one to print.
texts(): Hebrew with no original, a company's analysis: slips of writing alone.

Nothing here talks to the network: ask(system, items, room) is given by the caller."""
import hashlib
import re

import hebrew

ITEMS = 8                 # headlines in one call
QUOTES = str.maketrans({"״": '"', "“": '"', "”": '"', "„": '"', "׳": "'", "’": "'", "‘": "'"})     # one letter for one, so places stay the same
HEB = re.compile(r"[\u05d0-\u05ea]")
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9.&'-]*")

HEADLINE_SYSTEM = """You compare the Hebrew of news headlines with their English, for a private investor in Israel. Every item has the English headline ("en"), the company it is about, and the Hebrew that was written for it ("he").
For every item first write "back": the Hebrew put into English word for word, as it stands, mistakes included. Then hold "back" against "en" and list under "faults" only words of the Hebrew that are wrong, which is one of two things:
1. They say something else than the English does: a word with another meaning, the wrong one acts or is acted on, the name of a company or a product taken for ordinary words, a plan or a claim told as done, another figure, another date, a part of one thing turned into a part of another.
2. They are not sound Hebrew: a word that does not exist, is cut or misspelled, a missing letter, words that do not agree with each other.
No fault: leaving something out; saying it shorter, or in other words that mean the same; a detail that the English headline does not have, as long as it does not contradict it; a name written in Latin letters; a plain style.
For each fault give "wrong": the fewest neighbouring words that must change, copied exactly from the Hebrew; "because": what they say against what the English says, in a few English words; "right": the Hebrew words to put in their place, so that the headline reads well with everything else left as it is.
Most headlines have no fault, and then "faults" is [].
Example: "Acme taps new chief to end sales slump" as "Acme מקישה על מנכ״ל חדש כדי לסיים את הירידה במכירות": {"i":0,"back":"Acme knocks on a new CEO in order to end the decline in sales","faults":[{"wrong":"מקישה על","because":"knocks on, not appoints","right":"ממנה"}]}. "Acme beats estimates as chip sales double" as "Acme עקפה את התחזיות" has none.
Return only JSON: {"items":[{"i":0,"back":"...","faults":[]}]}, one entry for every item."""

PICK_SYSTEM = """Every item has an English headline ("en"), the company it is about, and two Hebrew versions of it, "a" and "b", that differ in a few words. Choose the one to print for an investor in Israel: the one that says what the English says, of the right company and with the right figures, in correct Hebrew. Being exact comes before style. "best" is "a" or "b", or "" when neither is better than the other.
Return only JSON: {"items":[{"i":0,"best":"a"}]}, one entry for every item."""

TEXT_SYSTEM = """You proofread Hebrew texts about listed companies. A machine wrote them, and a private investor in Israel will read them. Every item is one text ("he").
Find the slips: words that any Israeli editor would have to change because they are wrong, not because another wording is nicer. A slip is a word that does not exist, is cut or misspelled; a real word that makes no sense where it stands, most often one that looks or sounds like the right one; a missing letter or a missing short word; or neighbouring words that do not agree in gender, in number or in the article ה.
No slip: style, word order, repetition, long sentences, financial terms, names, words in Latin letters, figures.
For each slip give "i", the number of its text; "wrong": the fewest neighbouring words that must change, copied exactly; "right": the words to put in their place, so that the sentence reads well with everything else left as it is.
Example: "החברה נהנת מהביקוש לשירותי הענן שלו" has two: {"i":0,"wrong":"נהנת","right":"נהנית"}, {"i":0,"wrong":"שלו","right":"שלה"}.
Return only JSON: {"slips":[{"i":0,"wrong":"...","right":"..."}]}, and {"slips":[]} when there are none."""


def swap(text, wrong, right, most=5, more=3):
    """The text with one run of whole words replaced, or "" when that cannot be done for sure: the words do not stand in it
    exactly once, they are too many (most), or what replaces them is empty, the same, or longer than they by more than `more` words."""
    edge = " \t\n.,:;"
    flat, wrong = str(text or "").translate(QUOTES), str(wrong or "").translate(QUOTES).strip(edge)
    right = " ".join(str(right or "").strip(edge).split())
    if not wrong or not right or right.translate(QUOTES) == wrong or len(wrong.split()) > most or len(right.split()) > len(wrong.split()) + more:
        return ""
    found = list(re.finditer(rf"(?<!\w)(?<!\w[\"'])(?<!\w\w-){re.escape(wrong)}(?![\"'-]?\w)", flat))
    if len(found) != 1:
        return ""
    return str(text)[:found[0].start()] + right + str(text)[found[0].end():]


def figures(text):
    return re.findall(r"\d+(?:\.\d+)?", str(text or "").replace(",", ""))


def headline_fits(en, was, new):
    """May this Hebrew stand in place of the old one? It is Hebrew and of a headline's length, and has no broken word, no
    figure and no Latin word that neither the old one nor the English has."""
    low = lambda t: {w.lower().strip(".'-") for w in LATIN.findall(t)}
    return bool(HEB.search(new)) and 8 <= len(new) <= 170 and not set(figures(new)) - set(figures(en)) - set(figures(was)) \
        and not low(new) - low(en) - low(was) and not set(hebrew.broken(new)) - set(hebrew.broken(was))


def text_fits(was, new):
    """A correction of writing alone: the same figures and Latin words as before, and no broken word that was not there."""
    return sorted(figures(was)) == sorted(figures(new)) and sorted(LATIN.findall(was)) == sorted(LATIN.findall(new)) \
        and not set(hebrew.broken(new)) - set(hebrew.broken(was))


def _place(answer, n):
    """The number of the item an answer is about, or None."""
    try:
        i = int(answer["i"])
    except (KeyError, TypeError, ValueError):
        return None
    return i if 0 <= i < n else None


def _listed(got, key):
    rows = got.get(key) if isinstance(got, dict) else None
    return [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []


def headlines(items, ask, allowed=lambda eid, new: True):
    """Check translated headlines: [{"id", "company", "en", "he"}]. Returns a row for each that was answered, {"id", "en", "was",
    "back", "faults"}, with "he", the corrected headline, where the corrections could be put in and passed the checks
    (headline_fits, and the caller's own: allowed), and "pick": 1 when the model, shown both, chose it. None without an answer."""
    items = items[:ITEMS]
    if not items:
        return []
    got = ask(HEADLINE_SYSTEM, [{"i": i, "company": x["company"], "en": x["en"], "he": x["he"]} for i, x in enumerate(items)], 4000)
    if not got:
        return None
    rows = {}
    for a in _listed(got, "items"):
        i = _place(a, len(items))
        if i is None or i in rows:
            continue
        x = items[i]
        faults = [{k: str(f.get(k) or "")[:140] for k in ("wrong", "because", "right")} for f in _listed(a, "faults")][:3]
        rows[i] = {"id": x["id"], "en": x["en"][:170], "was": x["he"], "back": str(a.get("back") or "")[:200], "faults": faults}
        new = x["he"]
        for f in faults:
            new = swap(new, f["wrong"], f["right"]) or new
        if new != x["he"] and headline_fits(x["en"], x["he"], new) and allowed(x["id"], new):
            rows[i]["he"] = new
    pairs = [(i, r) for i, r in rows.items() if r.get("he")]
    if pairs:
        first = lambda r: int(hashlib.sha1((r["id"] + "|pick").encode()).hexdigest(), 16) % 2        # 1: the corrected one is "a"
        both = lambda r: (r["he"], r["was"]) if first(r) else (r["was"], r["he"])
        said = ask(PICK_SYSTEM, [dict({"i": n, "company": items[i]["company"], "en": r["en"]}, **dict(zip("ab", both(r)))) for n, (i, r) in enumerate(pairs)], 1000)
        for a in _listed(said, "items"):
            n = _place(a, len(pairs))
            if n is not None:
                r = pairs[n][1]
                r["pick"] = int(a.get("best") == ("a" if first(r) else "b"))
    return [rows[i] for i in sorted(rows)]


def texts(lines, ask):
    """Check Hebrew texts for slips of writing. Returns (rows, the texts with the slips mended), or None without an answer.
    A row: {"i", "wrong", "right", "ok"}: ok 0 for one that could not be put in or changed more than the writing."""
    got = ask(TEXT_SYSTEM, [{"i": i, "he": t} for i, t in enumerate(lines)], 3000) if lines else {"slips": []}
    if not isinstance(got, dict) or not isinstance(got.get("slips"), list):
        return None
    rows, new = [], list(lines)
    for a in _listed(got, "slips")[:60]:
        i = _place(a, len(lines))
        if i is None:
            continue
        wrong, right = (str(a.get(k) or "")[:100] for k in ("wrong", "right"))
        out = swap(new[i], wrong, right, most=3, more=1)
        ok = bool(out) and text_fits(new[i], out)
        rows.append({"i": i, "wrong": wrong, "right": right, "ok": int(ok)})
        if ok:
            new[i] = out
    return rows, new
