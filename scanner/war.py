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
close that is kept here after Israel struck Iran, in June 2025 (two sessions of Tel Aviv together, for the feed had no Sundays) and in
February 2026, all five banks of Tel Aviv that are followed rose, by 1 to 6 percent, as did the index and the four defence stocks, and
El Al fell. So a bank leans neither way now, and when a war begins the morning summary tells what each stock did those two times. Two
times are no forecast, and the message says so. The two dates were typed by hand; a headline of Jan 2 2027 speaks of "the two previous wars with Iran",
and the closes before them were those of ordinary days, but for the index of June 12 2025, which was down 1.8 percent on rumours of what came.
"""
import re
from datetime import timedelta

STARTS = (("2025-06-13", "יוני 2025"), ("2026-02-28", "פברואר 2026"))      # the earlier wars with Iran, by the day they began
WEEK = 5                     # closes, for the second number. The prices kept here lack the Sundays of Tel Aviv before 2026, so it is "about a week"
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
    """Does the headline tell of the fighting, which pulls this kind of stock neither way? Banks: all five rose by the first close both times, and the
    reader marked them -1 all the same, in 15 of the first 21 headlines of Jan 2 2027 and in two of the three after it was told otherwise: the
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


def then(book):
    """What a stock did when the earlier wars began: one (percent to the first close, percent to the fifth) for each of STARTS, None for one from before
    it was listed. book: its daily closes, {"d", "c"}, dividends taken out."""
    d, c, out = book.get("d") or [], book.get("c") or [], []
    for start, _ in STARTS:
        i = next((k for k, x in enumerate(d) if x >= start), None)
        out.append(tuple(round((c[i + k] / c[i - 1] - 1) * 100, 1) + 0.0 for k in (0, WEEK - 1)) if i and i + WEEK <= len(c) else None)
    return out


def precedents(rows, pct):
    """A block for the summary: rows [(name, then(book))], or "" with nobody who was there both times. pct writes a percent."""
    rows = [(name, got) for name, got in rows if got and all(got)]
    if not rows:
        return ""
    return "\n".join([f"🕰 <b>כשפרצו שתי המלחמות הקודמות עם איראן ({' · '.join(m for _, m in STARTS)})</b>",
                      *[f"• {name}: {' · '.join(pct(a) for a, _ in got)} (אחרי כשבוע: {' · '.join(pct(b) for _, b in got)})" for name, got in rows],
                      "<i>מהסגירה שלפני ועד הסגירה הראשונה שאחרי; ביוני 2025 בתל אביב אלה יומיים יחד. התחזיות של הבוקר הן לפי ימים רגילים, והמלחמה לא נכנסה לחישוב שלהן. פעמיים זה מעט מדי כדי לדעת מה יקרה הפעם, וזה לא סימן לקנות או למכור.</i>"])
