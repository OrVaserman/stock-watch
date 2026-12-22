"""What reaches the owner's phone, and when.

Three questions, each answered by plain functions that scan.py calls with what it knows:

- quiet hours: may this alert go out now, or does it wait for one message in the morning?
- headlines: does an important headline deserve an alert of its own, or does it repeat something already sent, or
  report something days old?
- sharp moves: is today's move unusual for this stock, and is it the stock alone or its whole sector?
"""
import functools
import html
import math
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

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
    """The morning message: everything that waited, weightiest kept if there is a lot, in the order it came."""
    n = len(held)
    head = "🌙 <b>בזמן שעות השקט</b>: " + ("התראה אחת" if n == 1 else f"{n} התראות")
    show = sorted(sorted(held, key=lambda r: -r.get("w", 0))[:HELD_SHOWN], key=lambda r: r["at"])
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
MONEY_RE = re.compile(r"(?:(?:us\$|usd|eur|nis|[$€₪£])\s?(\d+(?:,\d{3})*(?:\.\d+)?)\s?(m|mn|b|bn|t|tn|million|billion|trillion)|"      # $22B, USD 950m
                      r"(\d+(?:,\d{3})*(?:\.\d+)?)\s?(million|billion|trillion|bn|tn|מיליון|מיליארד|טריליון))\b")     # 4,490 million, but not "2M orders"
UNIT = {"מיליון": "m", "מיליארד": "b", "טריליון": "t"}
PLAIN_HE = frozenset("""של את על עם אל מן כי גם לא כל זה זו הוא היא הם אחרי לפני בין יותר פחות עוד רק כבר אבל או אם מה למה איך מי כך לפי נגד עד ללא
    חדש חדשה חברה חברת מניה מניית מניות בורסה שוק דולר שקל אחוז היום אתמול מחר שנה חודש שבוע הראשון ראשונה אומר אמר לאחר בעקבות במהלך תוך""".split())
RETOLD_ALL, RETOLD_PART = 0.38, 0.45


PLACES = {w: k for k, ws in {
    "china": "china chinese beijing סין", "eu": "eu europe european brussels אירופה", "germany": "germany german berlin bundeswehr גרמניה", "uk": "uk britain british london בריטניה",
    "japan": "japan japanese tokyo יפן", "korea": "korea korean seoul קוריאה", "taiwan": "taiwan taiwanese טאיוואן", "india": "india indian הודו",
    "saudi": "saudi riyadh סעודיה", "gulf": "uae emirati emirates qatar kuwait bahrain dubai", "poland": "poland polish פולין", "netherlands": "netherlands dutch הולנד",
    "france": "france french צרפת", "italy": "italy italian איטליה", "spain": "spain spanish ספרד", "greece": "greece greek יוון", "nordic": "finland finnish sweden swedish norway norwegian denmark danish פינלנד שוודיה",
    "romania": "romania romanian רומניה", "ukraine": "ukraine ukrainian kyiv אוקראינה", "russia": "russia russian moscow kremlin רוסיה", "iran": "iran iranian tehran איראן",
    "israel": "israel israeli idf ישראל", "singapore": "singapore singaporean", "australia": "australia australian אוסטרליה", "canada": "canada canadian קנדה",
    "turkey": "turkey turkish טורקיה", "latin": "mexico mexican brazil brazilian argentina chile", "asia": "philippines vietnam thailand indonesia malaysia"}.items() for w in ws.split()}
PARTIES = frozenset("""openai microsoft amazon google alphabet meta apple tesla oracle intel broadcom samsung tsmc hynix micron spacex l3harris lockheed boeing rtx
    raytheon northrop anduril coreweave nebius softbank dell cisco ibm salesforce palantir nvidia amd anthropic kratos elbit rafael iai aerovironment karman qualcomm
    arm marvell xai mistral airbus rheinmetall leidos saic""".split())


def gist(title, names=()):
    """What a headline is about, as a set of words: without the company's own names (lower case) and the words every
    headline has, sums of money written one way, and English words that say the same thing made one."""
    text = re.sub(r"[’']s\b", "", str(title or "").lower().replace("‘", "'"))
    text = MONEY_RE.sub(lambda m: f" ${(m[1] or m[3]).replace(',', '')}{UNIT.get(m[2] or m[4], (m[2] or m[4])[0])} ", text)
    out = set()
    for w in re.findall(r"[\u05d0-\u05ea]{3,}", text):       # Hebrew: without a one-letter prefix, cut to its first five letters
        bare = w[1:] if w[0] in "והבלמשכ" and len(w) >= 5 else w
        if not {w, bare} & PLAIN_HE and not {w, bare} & set(names):
            out.add(bare[:5])
    for w in re.findall(r"\$?[a-z0-9][a-z0-9&%.+\-]*", text):
        w = w.strip(".") if w in SAME else w.strip(".+-")
        for x in [w] if w in SAME or any(c.isdigit() for c in w) else w.split("-"):
            if len(x) > 1 and x not in PLAIN and x not in names:
                bare = x[:-1] if len(x) >= 5 and x.endswith("s") and not x.endswith("ss") else x      # drones, drone
                out.add(SAME.get(x) or PLACES.get(x) or SAME.get(bare) or PLACES.get(bare) or bare)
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
    return [float(w[1:-1]) * {"m": 1, "b": 1e3, "t": 1e6}[w[-1]] for w in ws if re.fullmatch(r"\$\d+(\.\d+)?[mbt]", w)]


def retold(title, other, names, weigh, general=False):
    """Do two headlines about one company tell the same event? At least three words in common, which carry most of
    what both say together, or of what the shorter one says. For general news only the first holds: a long headline
    there takes in half the subjects of the day. Two that name different sums are two events. On the 102 important
    headlines of Dec 18 to 22 this found 16 repeats, all of them real (seven for one Karman contract), and took no
    new event for an old one."""
    a, b = gist(title, names), gist(other, names)
    both, sa, sb = a & b, _sums(gist(title, names)), _sums(gist(other, names))
    if len(both) < 3 or (sa and sb and not any(abs(x - y) <= 0.15 * max(x, y) for x in sa for y in sb)):
        return False
    total = lambda ws: sum(max(0.1, weigh(w)) for w in ws)
    return total(both) / total(a | b) >= RETOLD_ALL or (not general and total(both) / min(total(a), total(b)) >= RETOLD_PART)


# ---- the steps of an affair --------------------------------------------------------------------------------
# One affair makes hundreds of headlines, and only its new steps are worth an alert. Until Dec 23 a headline was
# chained to any earlier one that shared two words with it, and a chain rang once: rebuilt from the archive, one chain
# held 739 headlines on chip exports. On a copy of the live state of that night, "China hits back at chip law with
# rare earth export ban" would have been dropped without a trace. Now a headline that resembles one already alerted
# is a repeat only if it reports no step that those did not.
COMING = re.compile(  # what is still ahead, or only possible: a vote to come is not a vote
    r"\bto (?:vote|pass|sign|approve|win|cut|raise|hike|buy|acquire|join|sell|award)\b|\b(?:will|would|could|may|might|set (?:to|for)|poised|"
    r"expected|expects?|prepar(?:e|es|ing)|plans?|weighs?|consider(?:s|ing)?|mulls?|eyes|seeks?|rush(?:es)? to|rac(?:e|es) to|"
    r"moves? to|up for|looms|proposed?|proposes|debates?|in talks|talks|(?:un)?likely|possible|odds|bets|hints?|signals?|nears?|if|unless|whether)\b|"
    r"\bvotes? (?:next|on|set|due|later|today|this|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b|צפוי|עשוי|מתכנ|במגעים")
BANKS = {"fed": r"\bfed\b|\bfomc\b|federal reserve|הפד", "ecb": r"\becb\b|european central bank", "boj": r"\bboj\b|bank of japan",
         "boe": r"\bboe\b|bank of england", "boi": r"bank of israel|בנק ישראל"}
RATES = {"up": r"\b(?:rais(?:es|ed)|hik(?:es|ed)|lift(?:s|ed))\b.{0,30}\brates?\b|\brate hike\b|העל(?:ה|את) .{0,5}ריבית",
         "down": r"\b(?:cuts?|lower(?:s|ed))\b.{0,25}\brates?\b|\brate cut\b|הור(?:יד|דת) .{0,5}ריבית",
         "hold": r"\b(?:holds?|held|keeps?|kept|leaves?|left)\b.{0,30}\brates?\b|הותיר"}
STEPS = {k: re.compile(v) for k, v in {
    "senate": r"\bsenate\b(?!-).{0,60}\b(?:pass(?:es|ed)?|approv(?:es?|ed)|clear(?:s|ed)|oks|okays|votes?,? (?:to|for|unanimously|\d+)|voted|nod)\b|\bpass(?:es|ed)? (?:us |u\.s\. |the )?senate\b",
    "house": r"(?<!white )\b(?:house|congress|lawmakers)\b(?!-).{0,60}\b(?:pass(?:es|ed|age)?|approv(?:es?|ed)|clear(?:s|ed)|votes?,? (?:to|for|unanimously|\d+)|voted|sends?|sent|"
             r"adopt(?:s|ed)|cracks? down|tightens)\b|\b(?:passed|approved|passage) (?:by |in )?(?:the |us |u\.s\. )*(?:house|congress)\b|"
             r"\b(?:heads?|sends?|sent|sending|goes) .{0,30}\btrump\b",
    "signed": r"\b(?:trump|biden|president|governor)\b.{0,40}\bsign(?:s|ed)\b|\bsigned into law\b|\bexecutive order\b|\btrump orders\b",
    "veto": r"\bveto(?:es|ed)\b",
    "answer": r"\bretaliat\w*|\bcounter-?measures?\b|\b(?:vows?|threatens?) .{0,25}measures\b|\bhits? back\b|\bsummons\b|\bsummoned\b",
    "rating": r"\b(?:s&p|moody'?s|fitch)\b.{0,60}\b(?:cuts?|lower(?:s|ed)|downgrad\w+|upgrad\w+|rais(?:es|ed))\b|\bcredit (?:rating|downgrade|upgrade)\b|דירוג (?:ה)?אשראי",
    "deal": r"\b(?:contracts?|deals?|agreements?|orders? (?:worth|valued|from|for))\b|\b(?:wins?|won|award(?:s|ed)|secur(?:es|ed)|lands|inks|bags) .{0,40}\b(?:orders?|package|"
            r"program|award)\b|\b(?:wins?|won|secur(?:es|ed)|awarded|lands|bags) .{0,12}\$|חוזה|עסקה|עסקת|הסכם|הזמנה|זכתה|זכייה",
    "approved": r"\b(?:regulators?|commission|germany|bundestag|parliament|fda|faa|ftc|cma|pentagon|cabinet|knesset|court)\b.{0,40}\b(?:clear(?:s|ed)?|approv(?:es?|ed)|pass(?:es|ed)|"
                r"green-?lights?)\b|\b(?:wins?|gets?|receives?) .{0,25}\bapproval\b|\bfinal approval\b|אישר|אישרה|אושר",
    "probe": r"\bprob(?:e|es|ed|ing)\b|\binvestigat\w+|\binquiry\b|\bsubpoena\w*|\braid(?:s|ed)\b|\bhearings?\b|\bgrill(?:s|ed)\b|\btestif\w+|\bfbi\b|חקירה|נחקר",
    "court": r"\bsu(?:es|ed)\b|\blawsuits?\b|\bcourt\b|\bjudge\b|\bruling\b|\bsettle(?:s|d|ment)\b|\bfine[ds]\b|תביעה|בית (?:ה)?משפט|קנס",
    "ban": r"\bban(?:s|ned)?\b|\bblock(?:s|ed)\b|\bsanction(?:s|ed)\b|\bblacklist\w*|\bsuspend(?:s|ed)\b|\bcuts? ties\b|\bsupply.chain '?risk|סנקציות",
    "leader": r"\bresign(?:s|ed|ation)\b|\bsteps? down\b|\bstepped down\b|\boust(?:s|ed)?\b|\breinstat\w*|\bappoint(?:s|ed)\b|\bsuccession\b|\binterim\b|"
              r"\bnew ceo\b|\bceo (?:quits|out)\b|התפטר|פורש מ|מונה ל|מנכ\"ל חדש",
    "results": r"\bresults\b|\bearnings\b|\bq[1-4]\b|\b(?:beats?|miss(?:es|ed))\b.{0,25}\b(?:estimates|expectations|forecasts?)\b|\b(?:revenue|sales|profits?)\b.{0,20}\b(?:rose|rises?|jump(?:s|ed)|doubl(?:es|ed)|gr(?:ows|ew)|f(?:alls?|ell)|up|down|growth|beats?|miss(?:es)?)\b|"
               r"תוצאות|דוחות|הרווח",
    "outlook": r"\bguidance\b|\boutlook\b|\b(?:rais(?:es|ed)|cuts?|lower(?:s|ed)|lift(?:s|ed)) .{0,25}\bforecasts?\b|העלתה את התחזית|הורידה את התחזית",
    "money": r"\bloans?\b|\bfinancing\b|\bbonds?\b|\b(?:share|stock|notes?|secondary|public) (?:sale|offering)\b|\bbuyback\b|\bdividend\b|\bstock split\b|\bconvertible\b|"
             r"\brais(?:es|ed) (?:usd |\$)|גיוס|אג\"ח|דיבידנד",
    "index": r"\b(?:join(?:s|ed|ing)?|added to|adds?|entry|enters?|inclusion)\b.{0,30}\b(?:nasdaq|s&p|index)\b|\b(?:nasdaq|s&p)\b.{0,15}\b(?:entry|inclusion|debut)\b",
    "buyer": r"\bacquir(?:e|es|ed|ing)\b|\bacquisition\b|\bmerger?\b|\bbuyout\b|\btakeover\b|רוכשת|רכישת|מיזוג",
    "slow": r"\bslow(?:s|ed|ing|down)?\b|\bpaus(?:e|es|ed)\b|\bbrakes?\b|\bto limit claude\b|מאטה|האטה",
    "recall": r"\brecall(?:s|ed)\b"}.items()}
STEPS_MACRO = {k: re.compile(v) for k, v in {        # words that mean this only in general news
    "truce": r"\bcease-?fire\b|\btruce\b|\bpeace deal\b|הפסקת אש", "war": r"\battack(?:s|ed)?\b|\bair ?strikes?\b|\binva(?:des|ded|sion)\b|\bstruck\b|תקיפה|תקפ",
    "tariff": r"\btariffs?\b|מכס", "cpi": r"\bcpi\b|\binflation (?:hits?|rose|rises|falls?|fell|slows?|jumps?|cools?)\b|מדד המחירים", "pce": r"\bpce\b",
    "jobs": r"\bpayrolls\b|\bjobs report\b|\bunemployment\b|\bjobless\b", "gdp": r"\bgdp\b"}.items()}
TO_COME = {"senate", "house", "signed", "deal", "approved", "money", "buyer", "index", "court"}     # these can also lie ahead
FIRM = {"senate", "house", "signed", "veto", "rating", "approved", "buyer", "results", "outlook"}   # a new one of these outweighs the reader's "again"
PUBLIC = {"senate", "house", "signed", "veto", "answer"}          # told on one company, these are told as general news too
BEHIND = re.compile(r"(?<=.{12})(?:\bin (?:the )?(?:wake|aftermath) of\b|\bamid(?:st)?\b|\bon the heels of\b|\bdespite\b|על רקע|בצל ).*$")
FIRST = re.compile(r"^(after|following|amid(?:st)?|in the wake of|despite)\b([^,]*),\s*(.+)$")
SINCE = re.compile(r"\b(?:after|following|as)\b|לאחר|אחרי|בעקבות")
def _plain(title):
    return re.sub(r"\s+", " ", str(title or "").lower().replace("’", "'").replace("‘", "'")).strip()


@functools.lru_cache(maxsize=6000)
def steps(title, general=False):
    """What a headline says was done, as a set of names ("house", "rating", "fed up"): of its main clause, or, when
    that only says a price moved, of the cause it gives ("Chip stocks fall after Congress passes ..."). The
    background it mentions ("amid the Nvidia probe") is not a step, and neither is one still ahead or only possible."""
    text = _plain(title)
    first = FIRST.match(text)
    main, cause = (first.group(3), first.group(2) if first.group(1) in ("after", "following") else "") if first else (BEHIND.sub("", text), "")
    if not cause:
        halves = SINCE.split(main, maxsplit=1)
        main, cause = halves[0], halves[1] if len(halves) > 1 else ""

    def done(part):
        out = set()
        for clause in re.split(r"[;:|–—]|,(?! ?\d)| - |\. |\b(?:that|which)\b", part):
            got = {k for k, r in STEPS.items() if r.search(clause)} | ({k for k, r in STEPS_MACRO.items() if r.search(clause)} if general else set())
            banks = [b for b, r in BANKS.items() if re.search(r, clause)]
            got |= {f"{b} {way}" for way, r in RATES.items() if banks and re.search(r, clause) for b in banks}
            if COMING.search(re.sub(r"\bvot(?:es|ed)\b[^a-z]*\bto\b", "", clause)):      # "votes 331-0 to pass" is done
                got = {k for k in got if k not in TO_COME and " " not in k}
            out |= got
        return out
    return frozenset(done(main) or done(cause))


def _marks(title, table):
    ws = re.findall(r"[a-z0-9]+|[\u0590-\u05ff]+", _plain(title))
    if table is PLACES:
        return {PLACES[w] for w in ws if w in PLACES} | {PLACES[w[1:]] for w in ws if w[1:] in PLACES and "\u05d0" <= w[0] <= "\u05ea"}
    return {w for w in ws if w in table}


def _one_sum(a, b):
    """Do the words of two headlines hold the same sum of money, within 3%?"""
    return any(abs(x - y) <= 0.03 * max(x, y) for x in _sums(a) for y in _sums(b))


def same_affair(title, other, names, weigh, general=False):
    """Could two headlines be about one affair? They share the sum of money, or most of their telling words (retold),
    or at least two telling words that are a fifth of all theirs. Not when they name different sums or different
    countries. A company signs many contracts, so for two of those the few words are not enough."""
    a, b = gist(title, names), gist(other, names)
    pa, pb = _marks(title, PLACES), _marks(other, PLACES)
    if pa and pb and not pa & pb:
        return False
    if _one_sum(a, b):
        return True
    sa, sb = _sums(a), _sums(b)
    if sa and sb and not any(abs(x - y) <= 0.15 * max(x, y) for x in sa for y in sb):
        return False
    if any(" " in k for k in steps(title, general) & steps(other, general)):
        return True                                                   # one bank moved its rate one way
    deals = [bool({"deal", "buyer"} & steps(t, general)) for t in (title, other)]
    if any(deals) and not general:
        ca, cb = _marks(title, PARTIES) - set(names), _marks(other, PARTIES) - set(names)
        if ca and cb and not ca & cb:
            return False
    return retold(title, other, names, weigh, general) or (not all(deals) and _near(a, b, weigh if general else None))


def _near(a, b, weigh=None):
    """At least two telling words in common, and a fifth of all theirs. In general news a fifth by how telling they
    are: "China", "chip" and "export" were in half the headlines of the week, and "Trump told Xi he would export
    more chips" is no repeat of "China's rare earth controls and US chip curbs"."""
    size = (lambda ws: sum(max(0.1, weigh(w)) for w in ws)) if weigh else len
    return len(a & b) >= 2 and size(a & b) / size(a | b) >= 0.2


def same_event(title, other, names, weigh, general=False):
    """Do two headlines on one company report the same thing: one affair, and the same steps of it?"""
    return steps(title, general) == steps(other, general) and same_affair(title, other, names, weigh, general)


def hold_back(e, log, now, names=(), weigh=None):
    """Why an important headline does not get an alert of its own, or "" when it does.

    "old": it was published more than a day and a half ago. Of the 57 alerts sent from Dec 18 to 22, nine were for
    headlines more than a day old, with nothing in the message to say so: on Dec 21 "AMD jumps 10%" went out for
    Friday's move while the stock was down.
    "again": it is no weightier than an alert of the last three days, does not point the other way, and either its
    words are about the same affair (same_affair) and it reports no step that the alerts on it did not (steps), or
    the reader, given those alerts, found that it repeats one. The reader's word does not hold for a step that is
    firm and new, such as a vote or a rating. A general headline and one on a company repeat each other when they are
    nearly the same words or report the same vote or rating, and a general one also when it only returns to an
    affair of state that was told on a company. 25 of the 57 were about the same company, kind and direction as an alert of the
    day before; but among them were real news (Anthropic's decision to slow down, a day after its head called for
    regulation), so kind and direction alone do not decide.

    Such a headline stays on the site, counts in the forecast like any other, and is mentioned in the next summary."""
    weight, general = e.get("weight", 1), e["stockId"] == "macro"
    if weight < 5 and now - _at(e["at"]) > timedelta(hours=OLD_HOURS):
        return "old"
    told = [t for t in log or [] if now - _at(t["at"]) < timedelta(hours=TOLD_HOURS)
            and t.get("w", 1) >= weight and t.get("d", 0) * (e.get("dir") or 0) >= 0]
    said = lambda t: steps(t["t"], t["s"] == "macro")
    known = lambda ts: set().union(*(said(t) for t in ts))
    mine, own = steps(e["title"], general), [t for t in told if t["s"] == e["stockId"]]
    if weigh:
        words = gist(e["title"])
        across = lambda t: (general or t["s"] == "macro") and (
            retold(e["title"], t["t"], (), weigh, True)
            or (mine & FIRM & said(t) and _near(words, gist(t["t"])))
            or (general and PUBLIC & said(t) and _near(words, gist(t["t"]), weigh)))
        like = [t for t in told if (same_affair(e["title"], t["t"], names, weigh, general) if t["s"] == e["stockId"] else across(t))]
        # "receives $200 million in funding" and "wins $200M" are one contract, whatever each calls it
        paid = {"deal", "money"} if any(_one_sum(words, gist(t["t"])) for t in like) else set()
        if like and not mine - known(like) - paid:
            return "again"
    if e.get("again") and own and not (mine & FIRM) - known(own):
        return "again"
    return ""


def remember(log, e, now_iso):
    """The alert log with one more headline in it."""
    log.append({"s": e["stockId"], "t": e["title"][:140], "d": e.get("dir") or 0, "w": e.get("weight", 1), "at": now_iso})
    del log[:-TOLD_KEEP]


def told_titles(log, now):
    """For the reader: the headlines already alerted for each company in the last three days, newest first. A vote or
    a threat between countries that was told on a company is on the general news' list too."""
    out = {}
    for t in sorted(log or [], key=lambda t: t["at"], reverse=True):
        if now - _at(t["at"]) < timedelta(hours=TOLD_HOURS):
            for sid in {t["s"]} | ({"macro"} if PUBLIC & steps(t["t"]) else set()):
                mine = out.setdefault(sid, [])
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
                outside="", about=""):
    """The alert on a sharp move: how big it is for this stock, what its sector and its market did, and the reason
    if one is known. peers: [(name, change)] of the sector's other stocks in the same market, on the same session.
    outside: "pre" or "post" when the move is outside regular hours in New York. about: where the reason comes from,
    when it is not this company's own news."""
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
        seen.append(f"{INDEX_HE.get(market, 'המדד')}: {_pct(index)}")
    view = sector_view(change, [c for _, c in peers], index)
    words = {"sector": "נראה כמו תנועה של כל הענף.", "market": "השוק כולו זז לאותו כיוון.",
             "alone": "הענף והשוק לא זזו איתה, אז כנראה מדובר בחברה עצמה."}.get(view, "")
    if seen:
        lines.append("↔️ " + ". ".join(seen) + "." + (f" {words}" if words else ""))
    lines.append(f"💡 סיבה אפשרית{f' ({_esc(about)})' if about else ''}: {_esc(why)}" if why else
                 "❓ עוד לא נמצאה סיבה בחדשות." if outside else "❓ לא נמצאה סיבה בחדשות. ממשיך לחפש בסריקות הבאות.")
    if outside and how not in ("more", "turned"):
        lines.append("🕐 המסחר עכשיו דליל. ב-9 מתוך 10 פעמים כאלה לפחות חצי מהתנועה נשארה בפתיחה." if outside == "pre" else
                     "🕐 המסחר אחרי הנעילה דליל. רק ב-6 מתוך 10 פעמים כאלה לפחות חצי מהתנועה נשארה בפתיחה שאחריה.")
    return "\n".join(lines)
