"""What reaches the owner's phone, and when.

Three questions, each answered by plain functions that scan.py calls with what it knows:

- quiet hours: may this alert go out now, or does it wait for one message in the morning?
- headlines: does an important headline deserve an alert of its own, or does it repeat something already sent, or
  report something days old?
- sharp moves: is today's move unusual for this stock, and is it the stock alone or its whole sector?
"""
import html
import math
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import war

IL = ZoneInfo("Asia/Jerusalem")
LRM = "\u200e"


def _at(text):
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def _esc(text):
    return html.escape(str(text or ""), quote=False)


def _pct(v):
    """A signed percentage that keeps its sign on the left inside Hebrew text."""
    return f"{LRM}{v:+.1f}%{LRM}"


# ---- quiet hours -----------------------------------------------------------------------------------------
QUIET_DEFAULT = "00:00-07:00"    # Israel time. New York closes at 23:00 and results come out until about 23:30
URGENT = "🔔"                     # a price the owner asked to be told about goes out at any hour
HELD_KEEP = 80                   # alerts kept through a night
HELD_SHOWN = 12                  # of them written out in the morning message, the weightiest


def clock(text):
    """ "7", "07:30", "7.30" or "0730" as minutes after midnight, or None when it is not a time of day."""
    m = re.fullmatch(r"(\d{1,2})(?:[:.]?(\d{2}))?", str(text or "").strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if h == 24 and mi == 0:
        h = 0
    return h * 60 + mi if h < 24 and mi < 60 else None


def hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_quiet(arg):
    """The setting a /quiet command asks for: "HH:MM-HH:MM", "off", or None when it cannot be read."""
    arg = str(arg or "").strip().lower()
    if arg in ("off", "כבוי", "ביטול"):
        return "off"
    parts = [p for p in re.split(r"[\s_\-–]+", arg) if p]
    if len(parts) != 2:
        return None
    a, b = clock(parts[0]), clock(parts[1])
    if a is None or b is None or a == b:
        return None
    return f"{hhmm(a)}-{hhmm(b)}"


def quiet_window(setting):
    """(from, to) in minutes after midnight in Israel, or None when quiet hours are switched off."""
    if setting == "off":
        return None
    a, _, b = (parse_quiet(setting) or QUIET_DEFAULT).partition("-")
    return clock(a), clock(b)


def is_quiet(now, window):
    if not window:
        return False
    t = now.astimezone(IL)
    m, (a, b) = t.hour * 60 + t.minute, window
    return a <= m < b if a < b else m >= a or m < b


def night_item(rec):
    """One held alert as it reads in the morning: what, when it came in, the headline, why it matters, the link."""
    lines = rec["text"].split("\n")
    lines[0] += f" · {_at(rec['at']).astimezone(IL):%H:%M}"
    if any(ln.startswith("🔗") for ln in lines):          # a headline: without the longer explanations
        lines = [ln for i, ln in enumerate(lines) if i < 2 or ln[:1] in "💡🔗🕐🔎"]
    return "\n".join(lines[:6])


def night_blocks(held):
    """The morning message: what waited, the weightiest first, for its first lines are all a phone shows of it; of one weight, in the order it came.
    On the morning of Jan 2 2027 the war would have stood last, under a correction and a testimony."""
    n = len(held)
    head = "🌙 <b>בזמן שעות השקט</b>: " + ("התראה אחת" if n == 1 else f"{n} התראות")
    show = sorted(held, key=lambda r: (-r.get("w", 0), r["at"]))[:HELD_SHOWN]
    if len(show) < n:
        head += f"\nכאן {len(show)} החשובות, וכל השאר באתר."
    return [head] + [night_item(r) for r in show]


def night_push(held):
    """The same as one phone notification: how many, and the headlines."""
    n = len(held)
    heads = []
    for r in sorted(held, key=lambda r: -r.get("w", 0))[:4]:
        lines = [re.sub(r"<[^>]+>", "", ln) for ln in r["text"].split("\n")]
        news = any(ln.startswith("🔗") for ln in lines) and len(lines) > 1
        heads.append("• " + (lines[1] if news else lines[0]))
    return "🌙 בזמן שעות השקט: " + ("התראה אחת" if n == 1 else f"{n} התראות") + "\n" + "\n".join(heads)


# ---- which headlines are worth an alert --------------------------------------------------------------------
OLD_HOURS = 36                   # published longer ago than this, a headline is no longer an alert
SAY_AGE_HOURS = 3                # older than this, the alert says when it was published
TOLD_HOURS = 72                  # how long an alerted headline counts as already told
TOLD_KEEP = 150
TOLD_SHOWN = 8                   # of them given to the reader with a company's new headlines


# The reader is asked whether a headline repeats what was already alerted, and sometimes misses the plainest case: on
# Dec 22 "S&P Downgrades Nvidia to AA-" rang a quarter of an hour after "Nvidia credit rating cut by S&P". So English
# headlines are also compared by their words, with the words that say the same thing in headlines counted as one.
SAME = {w: k for k, ws in {
    "cut": "cut cuts cutting lower lowers lowered downgrade downgrades downgraded slash slashes slashed",
    "rating": "rating ratings aaa aa+ aa aa- a+ a- bbb+ bbb bbb- bb+ bb bb-",
    "congress": "congress house senate lawmakers congressional", "bill": "bill bills legislation act law laws",
    "pass": "pass passes passed passing approve approves approved vote votes voted unanimously clears cleared",
    "chip": "chip chips semiconductor semiconductors chipmaker chipmakers", "export": "export exports exported",
    "curb": "curb curbs restriction restrictions restrict control controls limit limits limiting crack cracks crackdown tighten tightens tightening squeeze",
    "fall": "fall falls fell drop drops dropped slide slides slid sink sinks sank plunge plunges tumble tumbles tumbling shed sheds dip",
    "rise": "rise rises rose jump jumps jumped climb climbs climbed gain gains gained surge surges surged soar soars rally rallies",
    "retaliate": "retaliate retaliates retaliation countermeasures", "slow": "slow slows slowing slowdown pause pauses halt halts",
    "contract": "contract contracts deal deals agreement agreements award awards awarded order orders win wins won secure secures secured",
    "missile": "missile missiles", "germany": "germany german", "warn": "warn warns warning warned",
    "buy": "buy buys buying bought acquire acquires acquired acquisition purchase", "results": "result results earnings quarter quarterly"}.items() for w in ws.split()}
PLAIN = frozenset("""a an the of to in on for and or as at by with from is are was were be its it this that than into over after before
    amid while why how what who here us new says said say stock stocks share shares market markets company companies ceo chief could may
    might will would can more most up down not no one two first last week day today year monday tuesday wednesday thursday friday sunday
    saturday inc corp ltd holdings systems news report reports reportedly about their his her they you your out off all still just now has
    have had been being nyse nasdaq""".split())
MONEY_RE = re.compile(r"(?:usd|eur|[$€₪~])*\s?(\d+(?:\.\d+)?)\s?(m|mn|million|b|bn|billion|t|tn|trillion)\b")
RETOLD_ALL, RETOLD_PART = 0.38, 0.45


def gist(title, names=()):
    """What an English headline is about, as a set of words: without the company's own names (lower case) and the
    words every headline has, sums of money written one way, and words that say the same thing made one."""
    text = re.sub(r"[’']s\b", "", str(title or "").lower().replace("‘", "'"))
    text = MONEY_RE.sub(lambda m: f" {m.group(1)}{m.group(2)[0]} ", text)
    out = set()
    for w in re.findall(r"[a-z0-9][a-z0-9&%.+\-]*", text):
        w = w.strip(".") if w in SAME else w.strip(".+-")
        for x in [w] if w in SAME or any(c.isdigit() for c in w) else w.split("-"):
            x = SAME.get(x, x)
            if len(x) > 1 and x not in PLAIN and x not in names:
                out.add(x)
    return out


def term_weights(titles):
    """How telling each word is: the rarer among the headlines at hand, the more."""
    seen = {}
    titles = list(titles)
    for t in titles:
        for w in gist(t):
            seen[w] = seen.get(w, 0) + 1
    return lambda w: math.log((len(titles) + 1) / (seen.get(w, 0) + 0.5))


def _sums(ws):
    """The sums of money among a headline's words, in millions."""
    return [float(w[:-1]) * {"m": 1, "b": 1e3, "t": 1e6}[w[-1]] for w in ws if re.fullmatch(r"\d+(\.\d+)?[mbt]", w)]


def other_sums(a, b):
    """Do two headlines' words name sums of money, and none in common (give or take 15%)?"""
    sa, sb = _sums(a), _sums(b)
    return bool(sa and sb) and not any(abs(x - y) <= 0.15 * max(x, y) for x in sa for y in sb)


def retold(title, other, names, weigh, general=False):
    """Do two headlines about one company tell the same event? At least three words in common, which carry most of
    what both say together, or of what the shorter one says. For general news only the first holds: a long headline
    there takes in half the subjects of the day. Two that name different sums are two events. On the 102 important
    headlines of Dec 18 to 22 this found 16 repeats, all of them real (seven for one Karman contract), and took no
    new event for an old one."""
    a, b = gist(title, names), gist(other, names)
    both = a & b
    if len(both) < 3 or other_sums(a, b):
        return False
    total = lambda ws: sum(max(0.1, weigh(w)) for w in ws)
    return total(both) / total(a | b) >= RETOLD_ALL or (not general and total(both) / min(total(a), total(b)) >= RETOLD_PART)


# "Secures a $17 billion loan" after "in talks for a $17 billion loan" is the next step and not a repeat
TALKED = frozenset("""talk talks weigh weighs weighing consider considers considering seek seeks seeking plan plans planning prepare
    prepares preparing mull mulls eye eyes eyeing may could might expected set moves propose proposes proposed wants near nears close
    likely ahead""".split())
DONE = frozenset("""secure secures secured sign signs signed complete completes completed approve approves approved win wins won award
    awards awarded pass passes passed launch launches launched buys bought acquires acquired clears cleared finalizes finalized halts
    halted suspends suspended bars blocks blocked imposes imposed adopts adopted restricts restricted limits cuts lowers raises""".split())
AGREE = 0.25


def next_step(title, told):
    """Does a headline say that something is done, which the alert told as being talked about?"""
    new, old = (set(re.findall(r"[a-z]+", str(t or "").lower())) for t in (title, told))
    return bool(new & DONE) and bool(old & TALKED) and not old & DONE


# In a gist: a sum of money, or the count of a vote in a full house ("331-0"; "10-2" comes back at every meeting of the Fed)
FIGURE_RE = re.compile(r"\d+(?:\.\d+)?[mbt]|\d{3}-\d{1,3}")
# Words that add nothing to a story when no older report used them: how much, more or less, and who tells it
FILLER = frozenset("""worth roughly approximately nearly around almost some total totaling totalling valued value via per exclusive update updated
    breaking live watch video sources source according bloomberg reuters times nikkei cnbc wsj journal barron barrons ap ft axios yahoo post
    big huge massive major record largest biggest""".split())
NOT_RE = re.compile(r"\b(?:not?|never|without|nor)\b|n[’']t\b", re.I)          # a gist leaves these out
SAID_OUTLETS, SAID_CLOSE = 2, 0.45


def nothing_new(title, older, names, weigh):
    """The older reports, [(title, outlet)] on the same company, that already told all that a headline says, by their places in
    the list; or [] when it may say something new, which is what it takes to be in doubt.
    Only for a headline with a sum of money or the count of a vote, which binds it to one event: at least two outlets had the
    same figure in much the same words, and between them they said every word of it that means something ("House passes
    defense bill 331-0" is another bill, "signs" after "in talks" another step).
    The told list goes back three days, and a story comes round again later: on Dec 29 2026 "Karman secures US$950 million
    in long-term agreements" rang eight days after the first time, on Dec 30 "House passes chip export bill 331-0" eight
    days after the vote, on Dec 27 Elbit's German contract of Dec 17. Of 3,863 headlines of weight 3 and up kept from Dec
    10 to 31 it finds six, read by hand all of them old."""
    g = gist(title, names)
    figures = {w for w in g if FIGURE_RE.fullmatch(w)}
    if not figures or len(g) < 3:
        return []
    total = lambda ws: sum(max(0.1, weigh(w)) for w in ws)
    same, said = [], set()
    for i, (t, _) in enumerate(older):
        h = gist(t, names)
        both = g & h
        if both & figures and len(both) >= 2 and total(both) / min(total(g), total(h)) >= SAID_CLOSE and not next_step(title, t):
            same.append(i)
            said |= h
    if len({older[i][1] for i in same}) < SAID_OUTLETS or g - said - FILLER:
        return []
    return same if not NOT_RE.search(title) or any(NOT_RE.search(older[i][0]) for i in same) else []


def borne_out(title, told, names, weigh):
    """Do their own words bear out that a headline repeats an alert, once the model has said so? Two words in common that
    carry a quarter of what they say, no different sums, and not the next step. On the 292 headlines of Dec 10 to 23,
    marked by hand by the event they report, the rules alone send 172 alerts on 103 of 110 events. The model's word
    alone silences 50 of them and six events with them, and tells of Anthropic's slowdown 13 hours late; borne out by
    the words and by the reader's weights (scan.borne) it silences 28, and with them one event, a headline on China's rare
    earths that says nothing of what happened. All of this was set on those same two weeks: only headlines from after
    Dec 23 can tell whether it holds."""
    a, b = gist(title, names), gist(told, names)
    both = a & b
    if len(both) < 2 or other_sums(a, b) or next_step(title, told):
        return False
    total = lambda ws: sum(max(0.1, weigh(w)) for w in ws)
    return max(total(both) / total(a | b), total(both) / min(total(a), total(b))) >= AGREE


def only_a_move(e, priced):
    """Did the reader find that the headline only reports a price move, of a stock whose price is followed (priced)? A
    sharp move has an alert of its own, which names the reason. What a leader said is news also when the price moved.
    Of the 178 alerts the rules would have sent on the important headlines of Dec 10 to 23, marked by hand by the event
    each reports, that is six, and no event went untold for it."""
    return bool(priced) and e.get("kind") == "move" and e.get("rule") != "statement"


def hold_back(e, log, now, names=(), weigh=None):
    """Why an important headline does not get an alert of its own, or "" when it does.

    "old": it was published more than a day and a half ago. Of the 57 alerts sent from Dec 18 to 22, nine were for
    headlines more than a day old, with nothing in the message to say so: on Dec 21 "AMD jumps 10%" went out for
    Friday's move while the stock was down.
    "again": the reader, given what was already alerted for this company, found that it repeats it, or its words say
    so (retold), and it is no weightier than what was sent. 25 of the 57 were about the same company, kind and direction as an alert of the
    day before; but among them were real news (Anthropic's decision to slow down, a day after its head called for
    regulation), so kind and direction alone do not decide.

    The war has a measure of its own: after an alert on it another one waits some hours, unless it is weightier (war.spoken_for).

    Such a headline stays on the site, counts in the forecast like any other, and is mentioned in the next summary."""
    weight = e.get("weight", 1)
    if weight < 5 and now - _at(e["at"]) > timedelta(hours=OLD_HOURS):
        return "old"
    if war.spoken_for(e, log, now, _at):
        return "again"
    for t in log or []:
        if (t["s"] == e["stockId"] and now - _at(t["at"]) < timedelta(hours=TOLD_HOURS)
                and t.get("w", 1) >= weight and t.get("d", 0) * (e.get("dir") or 0) >= 0
                and (e.get("again") or (weigh and retold(e["title"], t["t"], names, weigh, e["stockId"] == "macro")))):
            return "again"
    return ""


def remember(log, e, now_iso):
    """The alert log with one more headline in it."""
    log.append({"s": e["stockId"], "t": e["title"][:140], "d": e.get("dir") or 0, "w": e.get("weight", 1), "at": now_iso})
    del log[:-TOLD_KEEP]


def told_titles(log, now):
    """For the reader: the headlines already alerted for each company in the last three days, newest first."""
    out = {}
    for t in sorted(log or [], key=lambda t: t["at"], reverse=True):
        if now - _at(t["at"]) < timedelta(hours=TOLD_HOURS):
            mine = out.setdefault(t["s"], [])
            if len(mine) < TOLD_SHOWN and t["t"] not in mine:
                mine.append(t["t"])
    return out


def age_line(at, now):
    """When a headline that is not fresh was published, or "" when it is."""
    t, n = _at(at).astimezone(IL), now.astimezone(IL)
    if now - _at(at) < timedelta(hours=SAY_AGE_HOURS):
        return ""
    days = (n.date() - t.date()).days
    day = "היום" if days == 0 else "אתמול" if days == 1 else f"ב-{t:%d.%m}"
    return f"🕐 פורסם {day} בשעה {t:%H:%M}"


# ---- sharp moves -------------------------------------------------------------------------------------------
SHARP_SWINGS = 1.5               # a move this many times the stock's usual day is sharp ...
SHARP_MIN = 2.5                  # ... if it is also at least this many percent
SHARP_ALWAYS = 8.0               # and this is sharp for any stock
SHARP_UNKNOWN = 4.0              # for a stock too new to have a usual day
SWING_DAYS, SWING_MIN_DAYS = 60, 10
SHARP_WORDS_MAX = 3              # alerts on one session's move, at most
SECTOR_HE = {"banks": "מניות בנקים", "defense": "מניות ביטחוניות", "aviation": "מניות תעופה",
             "ai": "מניות AI ושבבים", "tech": "מניות AI ושבבים", "chips": "מניות AI ושבבים"}
INDEX_HE = {".TA": "ת״א-125", "": "S&P 500"}


def usual_swing(closes):
    """The stock's usual daily move in percent: the root mean square of its last 60 sessions before the latest one.
    closes: [(time, close)], oldest first. None for a stock with fewer than ten."""
    c = [p for _, p in closes][-(SWING_DAYS + 2):-1]
    chg = [(b / a - 1) * 100 for a, b in zip(c, c[1:]) if a]
    return math.sqrt(sum(x * x for x in chg) / len(chg)) if len(chg) >= SWING_MIN_DAYS else None


def sharp_step(swing):
    """How large a move has to be to be sharp for a stock with this usual day."""
    return SHARP_UNKNOWN if swing is None else min(SHARP_ALWAYS, max(SHARP_MIN, SHARP_SWINGS * swing))


def is_sharp(change, swing):
    """Unusual for this stock. Until Dec 22 the line was 4% for every stock: over the last three months a jumpy
    stock (AMD, Karman, AeroVironment) crossed it on every second day, and Bank Hapoalim on two days of 43."""
    return change is not None and abs(change) >= sharp_step(swing)


def grew(last, change, swing, step=None):
    """Is a move already reported worth another word? "more" when it grew by another sharp step in the same
    direction (or by the given step), "turned" when it crossed over into a sharp move the other way, "" otherwise."""
    if not is_sharp(change, swing):
        return ""
    if last * change < 0:
        return "turned"
    return "more" if abs(change) - abs(last) >= (step or sharp_step(swing)) else ""


# Outside regular hours the line is lower: a stock has not had its whole day yet. Measured on two years of hourly
# prices, at the hour the alert would really have fired (2,900 days of six stocks, Dec 23). At one usual day: 3.5 such
# alerts a week, of which one is new (the others only come earlier than the regular alert would). Before the open, 91%
# of 257 such moves were still at least half there in the opening price, and none had turned; after the close, 60% of
# 92, and 20% had turned. At 0.8 of a usual day two alerts a week would be new ones.
OUTSIDE_SWINGS = 1.0
OUTSIDE_WORDS_MAX = 2            # alerts on one move outside regular hours, at most
OUTSIDE_HE = {"pre": "לפני הפתיחה בניו יורק", "post": "אחרי הנעילה בניו יורק"}


def outside_step(swing):
    return SHARP_MIN if swing is None else min(SHARP_ALWAYS, max(SHARP_MIN, OUTSIDE_SWINGS * swing))


def outside_word(last, held, swing):
    """What a move outside regular hours deserves: "new", "more", "turned" or nothing. last: the size already
    reported since the same close, or None. held: the part of the move two quarter hours in a row have shown."""
    step = outside_step(swing)
    if abs(held) < step:
        return ""
    if last is None:
        return "new"
    return "turned" if last * held < 0 else "more" if abs(held) - abs(last) >= step else ""


def sector_view(change, peers, index):
    """Did the stock move alone? peers: today's changes of the other stocks of its sector in the same market;
    index: its market's change today, or None. "sector", "market", "alone", or "" when there is nothing to go by."""
    sign = 1 if change > 0 else -1
    with_it = [p for p in peers if p * sign >= 1.0]
    if len(peers) >= 2 and len(with_it) * 3 >= len(peers) * 2:
        return "sector"
    if index is not None and index * sign >= 1.0:
        return "market"
    if len(peers) >= 2 or index is not None:
        return "alone" if not with_it and (index is None or index * sign < 0.5) else ""
    return ""


def sharp_block(name, change, swing, today, how="", last=None, peers=(), index=None, market="", sector="other", why=None,
                outside="", about="", behind=""):
    """The alert on a sharp move: how big it is for this stock, what its sector and its market did, and the reason
    if one is known. peers: [(name, change)] of the sector's other stocks in the same market, on the same session.
    outside: "pre" or "post" when the move is outside regular hours in New York. about: where the reason comes from,
    when it is not this company's own news. behind: what everything moves against, for a move with no reason of its own (a war that
    began since the last close)."""
    day = OUTSIDE_HE[outside] if outside else "היום" if today else "ביום המסחר האחרון"
    usual = f" (יום רגיל שלה: בערך {swing:.1f}% לכאן או לכאן)" if swing else ""
    if how == "more":
        head = f"⚡ <b>{_esc(name)}</b>: התנועה התחזקה, {_pct(change)} {day} (קודם דווח על {_pct(last)})"
    elif how == "turned":
        head = f"⚡ <b>{_esc(name)}</b>: התהפכה, {_pct(change)} {day} (קודם דווח על {_pct(last)})"
    elif outside:
        head = f"⚡ <b>{_esc(name)}</b> {day}: {_pct(change)} מול הסגירה" + (f" (יום מסחר רגיל שלם שלה: בערך {swing:.1f}%)" if swing else "")
    else:
        head = f"⚡ <b>{_esc(name)}</b>: תנועה חריגה {day}, {_pct(change)}{usual}"
    lines, seen = [head], []
    top = sorted(peers, key=lambda p: -abs(p[1]))[:3]
    if top:
        seen.append(f"{SECTOR_HE.get(sector, 'מניות דומות')} אחרות: " + ", ".join(f"{_esc(n)} {_pct(c)}" for n, c in top))
    if index is not None:
        seen.append(f"{_esc(INDEX_HE.get(market, 'המדד'))}: {_pct(index)}")
    view = sector_view(change, [c for _, c in peers], index)
    words = {"sector": "נראה כמו תנועה של כל הענף.", "market": "השוק כולו זז לאותו כיוון.",
             # an airline falls alone when a war begins, and it is not about the company
             "alone": "הענף והשוק לא זזו איתה" + ("." if behind and not why else ", אז כנראה מדובר בחברה עצמה.")}.get(view, "")
    if seen:
        lines.append("↔️ " + ". ".join(seen) + "." + (f" {words}" if words else ""))
    lines.append(f"💡 סיבה אפשרית{f' ({_esc(about)})' if about else ''}: {_esc(why)}" if why else
                 f"💡 הרקע: {_esc(behind)}. סיבה שנוגעת לחברה עצמה לא נמצאה." if behind else
                 "❓ עוד לא נמצאה סיבה בחדשות." if outside else "❓ לא נמצאה סיבה בחדשות. ממשיך לחפש בסריקות הבאות.")
    if outside and how not in ("more", "turned"):
        lines.append("🕐 המסחר עכשיו דליל. ב-9 מתוך 10 פעמים כאלה לפחות חצי מהתנועה נשארה בפתיחה." if outside == "pre" else
                     "🕐 המסחר אחרי הנעילה דליל. רק ב-6 מתוך 10 פעמים כאלה לפחות חצי מהתנועה נשארה בפתיחה שאחריה.")
    return "\n".join(lines)
