"""Slips of writing in the analyses of the companies.

The model names the wrong words of a text and what belongs in their place, and swap() puts that in: it may not write the text
anew. A correction has to look like the word it replaces, and the model, shown the passage with the old word and with the new
one without being told which is which, has to choose the new one.

For the alerts' headlines three ways were tried on Dec 31, 2026 and Jan 1, 2027, read by hand and dropped. Writing a headline
anew where the model found a fault: of 37 corrections 21 were better and 8 worse, some of them a right headline made wrong.
Swapping only the wrong words: of 9 that it chose in 82 headlines none was worse, but it mended two of the ten that were wrong.
Translating each a second time by itself and choosing blind between the two: clear faults in 10 of 88 headlines against 11,
with six right ones made wrong.

Nothing here talks to the network: ask(system, items, room) is given by the caller."""
import hashlib
import re
from difflib import SequenceMatcher

import hebrew

QUOTES = str.maketrans({"״": '"', "“": '"', "”": '"', "„": '"', "׳": "'", "’": "'", "‘": "'"})     # one letter for one, so places stay the same
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9.&'-]*")
ALIKE = 0.65              # how like the wrong word its correction must look: 0.67 to 0.94 in the slips of Jan 1; "עלייה" and "ירידה" are 0.6

WORD_SYSTEM = """Every item is one passage of a Hebrew text in two versions, "a" and "b", that differ in one place. Choose the one written in correct Hebrew: the right form of the word, agreement in gender, number and the article ה. "best" is "a" or "b", or "" when both are correct or both are wrong.
Return only JSON: {"items":[{"i":0,"best":"a"}]}, one entry for every item."""

TEXT_SYSTEM = """You proofread Hebrew texts about listed companies. A machine wrote them, and a private investor in Israel will read them. Every item is one text ("he").
Find the slips: words that any Israeli editor would have to change because they are wrong, not because another wording is nicer. A slip is a word that does not exist, is cut or misspelled; a real word that makes no sense where it stands, most often one that looks or sounds like the right one; a missing letter or a missing short word; or neighbouring words that do not agree in gender, in number or in the article ה.
No slip: style, word order, repetition, long sentences, financial terms, names, words in Latin letters, figures.
For each slip give "i", the number of its text; "wrong": the fewest neighbouring words that must change, copied exactly; "right": the words to put in their place, so that the sentence reads well with everything else left as it is.
Example: "החברה נהנת מהביקוש לשירותי הענן שלו" has two: {"i":0,"wrong":"נהנת","right":"נהנית"}, {"i":0,"wrong":"שלו","right":"שלה"}.
Return only JSON: {"slips":[{"i":0,"wrong":"...","right":"..."}]}, and {"slips":[]} when there are none."""


def _core(wrong, right):
    """The two without the words they share at the start and at the end: "מכרזים יוקרתים" for "מכרזים יוקרתיים" is one word for one."""
    a, b = wrong.split(), right.split()
    same = lambda x, y: x == y.translate(QUOTES)
    while len(a) > 1 and len(b) > 1 and same(a[0], b[0]):
        a, b = a[1:], b[1:]
    while len(a) > 1 and len(b) > 1 and same(a[-1], b[-1]):
        a, b = a[:-1], b[:-1]
    return " ".join(a), " ".join(b)


def swap(text, wrong, right, most=5, more=3):
    """The text with one run of whole words replaced, or "" when that cannot be done for sure: the words do not stand in it
    exactly once, they are too many (most), or what replaces them is empty, the same, or longer than they by more than `more` words.
    Words that are the same in both are only there to show the place: where the run as a whole is not found ("במכרזים יוקרתים"
    was copied without its first letter), what differs is enough."""
    edge = " \t\n.,:;"
    flat, wrong = str(text or "").translate(QUOTES), str(wrong or "").translate(QUOTES).strip(edge)
    right = " ".join(str(right or "").strip(edge).split())
    if not wrong or not right or right.translate(QUOTES) == wrong:
        return ""
    core = _core(wrong, right)
    if len(core[0].split()) > most or len(core[1].split()) > len(core[0].split()) + more:
        return ""
    for old, new in dict.fromkeys([(wrong, right), core]):
        found = list(re.finditer(rf"(?<!\w)(?<!\w[\"'])(?<!\w\w-){re.escape(old)}(?![\"'-]?\w)", flat))
        if len(found) == 1:
            return str(text)[:found[0].start()] + new + str(text)[found[0].end():]
        if len(found) > 1:
            return ""
    return ""


def like(wrong, right):
    """Is this the same word written right, and not another word in its place?"""
    a, b = (x.replace(" ", "") for x in _core(str(wrong).translate(QUOTES), str(right).translate(QUOTES)))
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= ALIKE


def figures(text):
    return re.findall(r"\d+(?:\.\d+)?", str(text or "").replace(",", ""))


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


def _choose(ask, pairs):
    """The model's choice in each pair, {"id", "old", "new"}, without telling which is the new one and in an order of its own.
    Returns {place: 1 for the new one, 0 for the old one or neither}."""
    first = lambda p: int(hashlib.sha1((p["id"] + "|pick").encode()).hexdigest(), 16) % 2        # 1: the new one is "a"
    got = ask(WORD_SYSTEM, [dict({"i": n}, **dict(zip("ab", (p["new"], p["old"]) if first(p) else (p["old"], p["new"])))) for n, p in enumerate(pairs)], 1000) if pairs else None
    return {n: int(a.get("best") == ("a" if first(pairs[n]) else "b")) for a in _listed(got, "items") for n in [_place(a, len(pairs))] if n is not None}


def _around(text, at, n=70):
    """The words of a text around a place, for a question about one word of it."""
    a = text.rfind(" ", 0, max(0, at - n)) + 1 if at > n else 0
    b = text.find(" ", at + n)
    return text[a:] if b < 0 else text[a:b]


def texts(lines, ask):
    """Check Hebrew texts for slips of writing. Returns (rows, the texts with the slips mended), or None without an answer.
    A row: {"i", "wrong", "right", "ok"}, "ok" 0 for a correction that could not be put in, or is another word rather than the same
    one written right; and "pick" 1 when the model then chose it over what was there. Only those are in the texts returned."""
    got = ask(TEXT_SYSTEM, [{"i": i, "he": t} for i, t in enumerate(lines)], 3000) if lines else {"slips": []}
    if not isinstance(got, dict) or not isinstance(got.get("slips"), list):
        return None
    rows, pairs, of = [], [], []
    for a in _listed(got, "slips")[:60]:
        i = _place(a, len(lines))
        if i is None:
            continue
        wrong, right = (str(a.get(k) or "")[:100] for k in ("wrong", "right"))
        new = swap(lines[i], wrong, right, most=3, more=1)
        rows.append({"i": i, "wrong": wrong, "right": right, "ok": int(bool(new) and like(wrong, right) and text_fits(lines[i], new))})
        if rows[-1]["ok"]:
            at = next(n for n, (x, y) in enumerate(zip(lines[i] + " ", new + " ")) if x != y)
            pairs.append({"id": f"{wrong}|{right}", "old": _around(lines[i], at), "new": _around(new, at)})
            of.append(len(rows) - 1)
    for n, chosen in _choose(ask, pairs).items():
        rows[of[n]]["pick"] = chosen
    new = list(lines)
    for r in rows:
        if r.get("pick"):
            new[r["i"]] = swap(new[r["i"]], r["wrong"], r["right"], most=3, more=1) or new[r["i"]]
    return rows, new
