"""News of the war: what counts as it, and how much of it reaches the owner.

On Jan 2 2027 at 02:57 in Israel MarketWatch wrote "Oil prices climb, bitcoin slides as U.S. and Israel launch new strikes on Iran". For the six
stocks of Tel Aviv on the list there was no weightier news that week, and that one headline was all the bot had of it: its rule for
war knew "strikes on", "missile attack" and "war with", and in Hebrew not even the word for a strike. So "U.S. strikes Iran" or
'צה"ל תוקף באיראן' in a paper that is read whole was passed by. Here a headline is about the war when it names both a side and an
act, in either language and in any order.

A war makes hundreds of headlines a day, and it is known to the owner from elsewhere. So it gets no search of its own: only the
papers that are read anyway are looked through. An alert on it is followed by another only when that is weightier or GAP_HOURS later;
the rest are on the site and in the next summary. And the reader is told to keep a 4 for a turn: one more day of fighting is a 2.

What a war does to prices is easily guessed wrong. The bot's rule and its instructions had banks fall on an escalation. But by the first
close after Israel struck Iran, in June 2025 and in February 2026, all five banks of Tel Aviv that are followed rose, by 1 to 6 percent, as did
the index and the four defence stocks, and El Al fell. So a bank leans neither way now, and when a war begins the morning summary and the site
tell what each stock did in the rounds before.

Which rounds: every one in which Israel and Iran fired at one another directly. The first list had two, typed from one headline of Jan 2 2027 that
spoke of "the two previous wars", and the same morning the owner asked about a third, the one day of June 2026. A list without a rule is never
whole, and it misleads: in the three rounds of 2025 and 2026 Bank Hapoalim rose each time and El Al fell each time, and the two of 2024 say
otherwise of both (El Al up 3.7 and 6.4 percent, the bank down 0.8 in the first). Left out by the rule: the strikes of the United States alone over
Hormuz, in July 2026, which Iran answered at American bases. Five times are no forecast, and the message says so.

Two things about the numbers. The prices kept here lack the Sundays of Tel Aviv, on which it traded until 2026, so in the first three rounds its
"first close" is two sessions together. And the fall often comes before: the index lost 0.6 to 4.5 percent in the five closes before four of the
five rounds, so a part of what followed may be relief. That is why the week before is counted as well, and shown on the stock's own page.
"""
import re
from datetime import datetime, timedelta

# The moment each round began, its month, and how long it went on. A moment and not a day: the missiles of Oct 1 2024 came after Tel Aviv had closed
# and while New York was trading. The last one is the war that goes on now: it is no earlier round of itself (earlier), only of the next one.
STARTS = (("2024-04-13T20:00:00Z", "אפריל 2024", "לילה אחד"), ("2024-10-01T16:30:00Z", "אוקטובר 2024", "ערב אחד"),
          ("2025-06-13T00:00:00Z", "יוני 2025", "12 יום"), ("2026-02-28T06:00:00Z", "פברואר 2026", "כ-40 יום"),
          ("2026-06-07T19:00:00Z", "יוני 2026", "יום אחד"), ("2027-01-02T00:57:00Z", "ינואר 2027", ""))
WEEK = 5                     # closes, for the week before and the week after: "about a week", and with the holidays of 2024 up to two
GAP_HOURS = 4                # between two alerts on the war that weigh the same
WAIT_MIN = 15                # an unread headline on it waits for the reader no longer than that, whatever the pace of the day ...
CALLS_A_DAY = 12             # ... so many times a day, and then it waits like the rest: a war brings one every few minutes
APART = timedelta(days=60)   # a headline that says again that a war began, within so long of the last one, tells of the same war

_SIDE = r"(?<![a-z])(?:iran(?:ians?)?|tehran|hezbollah|hizbollah|houthis?|hamas|hormuz)(?![a-z])"
_ACT = (r"(?<![a-z])(?:(?:air)?strikes?|struck|attack(?:s|ed|ing)?|bomb(?:s|ed|ings?|ardment)?|missiles?|rockets?|explosions?|blasts?|war|"
        r"retaliat(?:es?|ed|ing|ion)|hostilities|offensive|invasion|combat)(?![a-z])")
_HIT = (r"(?<![a-z])(?:(?:strikes?|attacks?|missiles?|rockets?|drones?|war)\s(?:on|at|hit|hits|toward|towards|against)\s(?:\w+\s)?israel"
        r"|(?<!anti-)israeli?\s(?:\w+\s){0,2}(?:airstrikes?|strikes|attacks|bombs|closes\s(?:its\s)?airspace))(?![a-z])")
_SIDE_HE = r"(?<!\w)[ולבמשהכ]{0,3}(?:איראן|איראני\w*|טהרן|חיזבאללה|חות[׳'’]?ים|חמאס|הורמוז)(?!\w)"
_ACT_HE = (r"(?<!\w)(?:[ושהבכמל]{0,3}(?:תקיפ\w+|תוקפ\w+|מתקפ\w+|הותקפ\w*|טיל|טילים|טילי|שיגור\w*|מלחמ\w+|הפצצ\w*|פיצוצ\w*|אזעק\w+|מטח\w*)"
           r"|[וש]?(?:תקפו?|תקפה|שיגר\w*|הפציצ\w*|התפוצצ\w*)|[ושה]?תוקף)(?!\w)")       # "נכנס לתוקף" is "came into force", not a strike
_HEAD = r"(?<![a-z])khamenei(?![a-z]).*?(?<![a-z])(?:killed|dead|assassinated|eliminated)(?![a-z])|חמינאי.*?(?<!\w)(?:חוסל|נהרג|מת)(?!\w)|(?:חיסול|חוסל).*?חמינאי"
_HOME_HE = r"המרחב האווירי\s(?:\w+\s){0,2}(?:נסגר|ייסגר|סגור|נפתח|ייפתח)|(?:סגירת|פתיחת) המרחב האווירי|פיקוד העורף"
ABOUT = re.compile("|".join([f"{_SIDE}.*?{_ACT}", f"{_ACT}.*?{_SIDE}", _HIT, f"{_SIDE_HE}.*?{_ACT_HE}", f"{_ACT_HE}.*?{_SIDE_HE}", _HEAD, _HOME_HE]), re.I | re.S)
CALM = re.compile(r"(?<![a-z])(?:ceasefires?|truce|peace (?:deal|talks|agreement)|war (?:will |would |could |may |has )?(?:ends?|ended)|war is over"
                  r"|end(?:s|ed|ing)? (?:of |to )?(?:the )?(?:(?:iran|israel|u\.?s|lebanon|gaza|ukraine|regional)[\w.-]* )?war)(?![a-z])|הפסק(?:ת|ות) (?:ה)?אש|הסכם שלום|(?<![א-ת])[בלו]?(?:סוף|סיום) ה?(?:מלחמה|לחימה)"
                  r"|ה(?:מלחמה|לחימה) (?:הסתיימה|תסתיים|מסתיימת|נגמרה|תיגמר|נפסקה|תיפסק)", re.I)      # its end: a rule of its own


def about(title):
    """Is the headline about the war? One on a ceasefire has a rule of its own and is not meant here."""
    return bool(title) and bool(ABOUT.search(title)) and not CALM.search(title)


_MONEY = re.compile(r"(?<![a-z])(?:ratings?|moody|fitch|deficit|interest|rates?|credit|loans?|banks?)(?![a-z])|דירוג|מודי|גירעון|ריבית|אשראי|הלווא|בנק", re.I)


def no_side(title, category):
    """Does the headline tell of the fighting, which pulls this kind of stock neither way? Banks: all five rose by the first close in June 2025 and in
    February 2026, and in the five rounds together it was 18 times of 25. The reader marked them -1 all the same, in 15 of the first 21 headlines of Jan 2 2027 and in two of the three after it was told otherwise: the
    analysis of Bank Hapoalim would have been written from four of them. A rating that is cut, or a deficit, is about money and keeps its mark."""
    return category == "banks" and about(title) and not _MONEY.search(title)


def unread(e):
    """A headline on the war or on its end, from a paper, that the reader has not seen yet."""
    title = e.get("title") or ""
    return e.get("stockId") == "macro" and e.get("classifiedBy") != "model" and (
        about(title) or bool(CALM.search(title) and re.search(f"{_SIDE}|{_SIDE_HE}|ישראל|israel", title, re.I)))


def spoken_for(e, log, now, at):
    """Was the owner alerted to the war in the last GAP_HOURS, by something that weighs no less? log: the alerts sent; at: reads a time."""
    return e.get("stockId") == "macro" and about(e.get("title")) and any(
        t["s"] == "macro" and about(t["t"]) and now - at(t["at"]) < timedelta(hours=GAP_HOURS) and t.get("w", 1) >= e.get("weight", 1) for t in log or [])


def turn(events, since, at, began=False):
    """The weightiest turn of the war since a moment, as the reader found it (a fact that weighs 4 or 5), or None. began: only one that weighs 5
    and is not about a ceasefire, whose end weighs as much as its beginning."""
    mine = [e for e in events if e.get("stockId") == "macro" and e.get("classifiedBy") == "model" and e.get("kind") == "fact" and e.get("weight", 1) >= 4
            and (about(e.get("title")) or (CALM.search(e.get("title") or "") and re.search(f"{_SIDE}|{_SIDE_HE}", e["title"], re.I))) and at(e["at"]) > since
            and (not began or (e["weight"] >= 5 and about(e["title"])))]
    return max(mine, key=lambda e: (e["weight"], e.get("quality", 0), e["at"]), default=None)


def earlier(at):
    """The rounds before the one that began at a moment. What began within APART of it is the same war."""
    return [r for r in STARTS if _moment(r[0]) < at - APART]


def _moment(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def then(book, rounds, closes):
    """What a stock did in each of these rounds: (percent to the first close after it began, percent to the fifth, percent over the five closes before
    it), or None for one from before it was listed. book: its daily closes, {"d", "c"}, dividends taken out; closes(day): when that day's trading ends."""
    d, c, out = book.get("d") or [], book.get("c") or [], []
    for start, *_ in rounds:
        began = _moment(start)
        near = (began - timedelta(days=1)).date().isoformat()
        i = next((k for k, x in enumerate(d) if x >= near and closes(x) > began), None)
        pct = lambda a, b: round((c[a] / c[b] - 1) * 100, 1) + 0.0
        out.append((pct(i, i - 1), pct(i + WEEK - 1, i - 1), pct(i - 1, i - 1 - WEEK) if i > WEEK else None) if i and i + WEEK <= len(c) else None)
    return out


def precedents(rounds, rows, pct):
    """A block for the summary. rounds: [(month, how long)]; rows: [(name, then(book))], of which only those who were there every time are told, or ""
    with nobody. pct writes a percent."""
    rows = [(name, got) for name, got in rows if got and len(got) == len(rounds) and all(got)]
    if not rows:
        return ""
    return "\n".join(["🕰 <b>מה עשו המניות בסבבי הלחימה הקודמים מול איראן</b>",
                      "לפי הסדר: " + " · ".join(month + (f" ({lasted})" if lasted else "") for month, lasted in rounds),
                      *[f"• {name}: {' · '.join(pct(g[0]).replace('+0.0%', '0.0%') for g in got)}" for name, got in rows],
                      "<i>עד הסגירה הראשונה שאחרי תחילת הסבב, מול הסגירה שלפניו (בתל אביב, לפני 2026, אלה יומיים יחד). התחזיות של הבוקר לא יודעות על המלחמה. "
                      "אלה מעט מקרים: הם לא אומרים מה יקרה הפעם, וזה לא סימן לקנות או למכור. השבוע שלפני כל סבב והשבוע שאחריו: באתר, בעמוד של כל מניה.</i>"])
