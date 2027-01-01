"""Known dates ahead: rate decisions, the American reports on jobs and prices, results, ex-dividend days and releases of
locked shares.

News tells what happened; these are days on which something is going to. On Jan 1 2027 the analysis of Anthropic named only
the release of its shares on Feb 2, though one was four days away, and no summary said that the Bank of Israel decides on
Monday. They go into the 09:00 summary, onto the page, and into what each analysis is given.

The dates of the year were read on Jan 2 2027 from the publishers' own pages, named beside each list. They do change (the
Fed moved its last meeting of 2027 in November 2026), so from WARN days before a list runs out the evening report says so.
Results and dividends come from Yahoo with the other key figures, and results days there are often an estimate.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IL, NY = ZoneInfo("Asia/Jerusalem"), ZoneInfo("America/New_York")
CHECKED = "2027-01-02"
WARN = 45
GENERAL = [
    # boi.org.il, "Interest rate announcement dates 2027-2028"
    {"kind": "boi", "at": (16, 0), "tz": IL, "what": "החלטת הריבית של בנק ישראל", "en": "Bank of Israel interest rate decision", "for": ("banks",),
     "days": "2027-01-04 2027-02-22 2027-04-05 2027-05-24 2027-07-05 2027-08-18 2027-09-27 2027-11-22 2028-01-03 2028-02-21 2028-04-03"},
    # federalreserve.gov, revised schedule of Nov 12 2026. October 26-27 is a meeting on strategy, without a decision
    {"kind": "fed", "at": (14, 0), "tz": NY, "what": "החלטת הריבית של הפד", "en": "Federal Reserve interest rate decision", "for": ("ai", "chips", "tech"),
     "days": "2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-11-17 2028-01-26"},
    # bls.gov, release schedule of 2027
    {"kind": "jobs", "at": (8, 30), "tz": NY, "what": "דוח התעסוקה בארה״ב", "en": "US jobs report", "for": (),
     "days": "2027-01-08 2027-02-05 2027-03-05 2027-04-02 2027-05-07 2027-06-04 2027-07-02 2027-08-06 2027-09-03 2027-10-08 2027-11-05 2027-12-03"},
    {"kind": "cpi", "at": (8, 30), "tz": NY, "what": "מדד המחירים לצרכן בארה״ב", "en": "US consumer price index", "for": (),
     "days": "2027-01-13 2027-02-11 2027-03-10 2027-04-13 2027-05-12 2027-06-10 2027-07-14 2027-08-11 2027-09-14 2027-10-14 2027-11-10 2027-12-10"},
]
# The staged end of the lock-up after Anthropic's listing, by its prospectus as many outlets quote it
COMPANY = {"ant": [("2027-01-05", "עד 303 מיליון מניות חסומות נפתחות למכירה", "up to 303 million locked shares may be sold from this day"),
                   ("2027-01-19", "עד 353 מיליון מניות חסומות נפתחות למכירה", "up to 353 million locked shares may be sold from this day"),
                   ("2027-02-02", "עד 353 מיליון מניות חסומות נפתחות למכירה", "up to 353 million locked shares may be sold from this day")]}
DAY = ("ב׳", "ג׳", "ד׳", "ה׳", "ו׳", "שבת", "א׳")


def rows(now, stocks, days=14):
    """What is due in the coming days, by Israel's clock, soonest first: [{"d", "t" (or None), "kind", "what", "en", "s"}].
    stocks: the page's, with their key figures. What was due earlier today is left out."""
    here = now.astimezone(IL)
    first, last = here.date(), here.date() + timedelta(days=days)
    out = []
    for g in GENERAL:
        for d in g["days"].split():
            at = datetime.combine(date.fromisoformat(d), datetime.min.time(), g["tz"]).replace(hour=g["at"][0], minute=g["at"][1]).astimezone(IL)
            if at > here and at.date() <= last:
                out.append({"d": at.date().isoformat(), "t": f"{at:%H:%M}", "kind": g["kind"], "what": g["what"], "en": g["en"], "s": None})
    for st in stocks:
        for d, what, en in COMPANY.get(st["id"], []):
            out.append({"d": d, "t": None, "kind": "shares", "what": what, "en": en, "s": st["id"]})
        f = st.get("fund") or {}
        if f.get("earnings"):
            out.append({"d": f["earnings"], "t": None, "kind": "results", "what": "דוחות רבעוניים (תאריך משוער)", "en": "quarterly results (estimated date)", "s": st["id"]})
        div = f.get("div") or {}
        if div.get("d"):
            out.append({"d": div["d"], "t": None, "kind": "div", "what": "יום האקס של הדיבידנד", "en": "ex-dividend day", "s": st["id"]})
    return sorted((r for r in out if first.isoformat() <= r["d"] <= last.isoformat()), key=lambda r: (r["d"], r["t"] or "00:00", r["s"] or ""))


def _say(r, names, esc):
    return (f"{r['t']} " if r["t"] else "") + (f"{esc(names.get(r['s'], r['s']))}: " if r["s"] else "") + r["what"]


def morning(now, stocks, esc=lambda t: t):
    """For the 09:00 summary: on Monday the whole week ahead, on other days today and tomorrow (on Friday and the weekend, the
    coming Monday too). Lines, or none."""
    here = now.astimezone(IL)
    wd, names = here.weekday(), {s["id"]: s["name"] for s in stocks}
    span = {0: 4, 4: 3, 5: 2, 6: 1}.get(wd, 1)
    got = rows(now, stocks, span)
    if not got:
        return []
    by = {}
    for r in got:
        by.setdefault(r["d"], []).append(_say(r, names, esc))
    today = here.date()
    word = lambda d: "היום" if d == today.isoformat() else "מחר" if d == (today + timedelta(days=1)).isoformat() else f"יום {DAY[date.fromisoformat(d).weekday()]}"
    return ["📅 <b>" + ("השבוע" if wd == 0 else "מתקרב") + "</b>: " + " · ".join(f"{word(d)} " + ", ".join(v) for d, v in by.items())]


def facts(now, stock, category, days=35):
    """For an analysis, in English: the releases of the company's shares and the decisions that touch its sector. Its results and
    dividends are among the key figures already."""
    touch = {g["kind"] for g in GENERAL if category in g["for"]}
    return [{"date": r["d"], "event": r["en"]} for r in rows(now, [stock], days) if r["kind"] == "shares" or r["kind"] in touch]


def runs_out(now):
    """A line for the evening report when one of the lists is about to end, or ""."""
    ends = min((g["days"].split()[-1], g["what"]) for g in GENERAL)
    left = (date.fromisoformat(ends[0]) - now.astimezone(IL).date()).days
    return f"📅 לוח המועדים של הבוט נגמר ב-{ends[0][8:10]}.{ends[0][5:7]} ({ends[1]}). צריך להוסיף את התאריכים של השנה הבאה." if left <= WARN else ""
