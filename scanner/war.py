"""News of the war: what counts as it, and how much of it reaches the owner.

On Jan 2 2027 at 02:57 in Israel MarketWatch wrote "Oil prices climb, bitcoin slides as U.S. and Israel launch new strikes on Iran". For the six
stocks of Tel Aviv on the list there was no weightier news that week, and that one headline was all the bot had of it: its rule for
war knew "strikes on", "missile attack" and "war with", and in Hebrew not even the word for a strike. So "U.S. strikes Iran" or
'צה"ל תוקף באיראן' in a paper that is read whole was passed by. Here a headline is about the war when it names both a side and an
act, in either language and in any order.

A war makes hundreds of headlines a day, and it is known to the owner from elsewhere. So it gets no search of its own: only the
papers that are read anyway are looked through. An alert on it is followed by another only when that is weightier or GAP_HOURS later;
the rest are on the site and in the next summary. And the reader is told to keep a 4 for a turn: one more day of fighting is a 2.
"""
import re
from datetime import timedelta

GAP_HOURS = 4                # between two alerts on the war that weigh the same
WAIT_MIN = 15                # an unread headline on it waits for the reader no longer than that, whatever the pace of the day

_SIDE = r"(?<![a-z])(?:iran(?:ians?)?|tehran|hezbollah|hizbollah|houthis?|hamas|hormuz)(?![a-z])"
_ACT = (r"(?<![a-z])(?:(?:air)?strikes?|struck|attack(?:s|ed|ing)?|bomb(?:s|ed|ings?|ardment)?|missiles?|rockets?|explosions?|blasts?|war|"
        r"retaliat(?:es?|ed|ing|ion)|hostilities|offensive|invasion|combat)(?![a-z])")
_HIT = (r"(?<![a-z])(?:(?:strikes?|attacks?|missiles?|rockets?|drones?|war)\s(?:on|at|hit|hits|toward|towards|against)\s(?:\w+\s)?israel"
        r"|(?<!anti-)israeli?\s(?:\w+\s){0,2}(?:airstrikes?|strikes|attacks|bombs|closes\s(?:its\s)?airspace))(?![a-z])")
_SIDE_HE = r"(?<!\w)[ולבמשהכ]{0,3}(?:איראן|איראני\w*|טהרן|חיזבאללה|חות[׳'’]?ים|חמאס|הורמוז)(?!\w)"
_ACT_HE = (r"(?<!\w)(?:[ושהבכמל]{0,3}(?:תקיפ\w+|תוקפ\w+|מתקפ\w+|הותקפ\w*|טיל|טילים|טילי|שיגור\w*|מלחמ\w+|הפצצ\w*|פיצוצ\w*|אזעק\w+|מטח\w*)"
           r"|[וש]?(?:תקפו?|תקפה|שיגר\w*|הפציצ\w*|התפוצצ\w*)|[ושה]?תוקף)(?!\w)")       # "נכנס לתוקף" is "came into force", not a strike
_HOME_HE = r"המרחב האווירי\s(?:\w+\s){0,2}(?:נסגר|ייסגר|סגור|נפתח|ייפתח)|(?:סגירת|פתיחת) המרחב האווירי|פיקוד העורף"
ABOUT = re.compile("|".join([f"{_SIDE}.*?{_ACT}", f"{_ACT}.*?{_SIDE}", _HIT, f"{_SIDE_HE}.*?{_ACT_HE}", f"{_ACT_HE}.*?{_SIDE_HE}", _HOME_HE]), re.I | re.S)
CALM = re.compile(r"(?<![a-z])(?:ceasefires?|truce|peace (?:deal|talks|agreement))(?![a-z])|הפסק(?:ת|ות) (?:ה)?אש|הסכם שלום", re.I)      # a rule of its own


def about(title):
    """Is the headline about the war? One on a ceasefire has a rule of its own and is not meant here."""
    return bool(title) and bool(ABOUT.search(title)) and not CALM.search(title)


def unread(e):
    """A headline on the war, from a paper, that the reader has not seen yet."""
    return e.get("stockId") == "macro" and e.get("classifiedBy") != "model" and about(e.get("title"))


def spoken_for(e, log, now, at):
    """Was the owner alerted to the war in the last GAP_HOURS, by something that weighs no less? log: the alerts sent; at: reads a time."""
    return e.get("stockId") == "macro" and about(e.get("title")) and any(
        t["s"] == "macro" and about(t["t"]) and now - at(t["at"]) < timedelta(hours=GAP_HOURS) and t.get("w", 1) >= e.get("weight", 1) for t in log or [])


def turn(events, since, at):
    """The weightiest turn of the war since a moment, as the reader found it (a fact that weighs 4 or 5), or None."""
    mine = [e for e in events if e.get("stockId") == "macro" and e.get("classifiedBy") == "model" and e.get("kind") == "fact" and e.get("weight", 1) >= 4
            and (about(e.get("title")) or (CALM.search(e.get("title") or "") and re.search(f"{_SIDE}|{_SIDE_HE}", e["title"], re.I))) and at(e["at"]) > since]
    return max(mine, key=lambda e: (e["weight"], e.get("quality", 0), e["at"]), default=None)
