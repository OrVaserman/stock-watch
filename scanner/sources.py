"""More places to hear news first, each read in its own format and handed on as plain items:
{title, summary, source, url, at}.

- news feeds read whole (not searched): the business sections of Globes, ynet and Maariv, the front pages of CNBC,
  Bloomberg, the Wall Street Journal and others, the defence trade press, and company press releases on PR Newswire,
- the Pentagon's daily list of contracts, and the halts of trading on Nasdaq,
- Finnhub's company news for US tickers (needs a free key, FINNHUB_API_KEY),
- posts by companies and their leaders on X (needs a paid token, X_BEARER_TOKEN; X charges per post read).

A key never travels in a URL (URLs end up in error messages); errors are reported as a short code only.

Every function takes the HTTP getter as an argument, so the tests can feed it canned answers.
"""
import html
import re
import threading
import time
from datetime import datetime, timedelta, timezone

# A search finds an article when the search engine has indexed it and ranks it high enough. Of the headlines of Dec 11 to Jan 1,
# half of Globes' were found more than six hours after they were out, a quarter of Bloomberg's and the Journal's more than
# three, and trade papers' on the smaller defence companies half a day later. A feed has them within minutes. Fields:
# lead: the company may be named in the opening lines only; macro: its headlines on rates, chip export rules and wars count too.
FEEDS = [
    {"id": "globes", "name": "גלובס שוק ההון", "source": "גלובס", "quality": 1.0,
     "url": "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=585"},
    {"id": "globes-all", "name": "גלובס, דף הבית", "source": "גלובס", "quality": 1.0, "macro": True,
     "url": "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=2"},
    {"id": "ynet", "name": "ynet כלכלה", "source": "ynet", "macro": True, "url": "https://www.ynet.co.il/Integration/StoryRss6.xml"},
    {"id": "maariv", "name": "מעריב כלכלה", "source": "מעריב", "macro": True, "url": "https://www.maariv.co.il/rss/rssfeedskalkalabaarez"},
    # TheMarker's feed (themarker.com/srv/tm-all-articles) was tried on Dec 22 for the Tel Aviv companies and
    # answered HTTP 403 to the scanner, like Maya and GlobeNewswire before it: not read.
    # GlobeNewswire's feed answered HTTP 403 to the scanner on every day from Dec 12 to Dec 21 and was removed;
    # PR Newswire is the wire that answers (the all-releases feed listed on its own RSS page)
    {"id": "prnewswire", "name": "הודעות לעיתונות (PR Newswire)", "source": "PR Newswire", "quality": 0.9, "tickers": True,
     "url": "https://www.prnewswire.com/rss/news-releases-list.rss"},
    {"id": "cnbc", "name": "CNBC", "source": "CNBC", "macro": True, "url": "https://www.cnbc.com/id/100003114/device/rss/rss.html"},
    {"id": "cnbc-tech", "name": "CNBC טכנולוגיה", "source": "CNBC", "url": "https://www.cnbc.com/id/19854910/device/rss/rss.html"},
    {"id": "bloomberg", "name": "Bloomberg שווקים", "source": "Bloomberg", "macro": True, "url": "https://feeds.bloomberg.com/markets/news.rss"},
    {"id": "bloomberg-tech", "name": "Bloomberg טכנולוגיה", "source": "Bloomberg", "url": "https://feeds.bloomberg.com/technology/news.rss"},
    {"id": "wsj", "name": "Wall Street Journal", "source": "WSJ", "macro": True, "url": "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain"},
    {"id": "marketwatch", "name": "MarketWatch", "source": "MarketWatch", "macro": True, "url": "https://feeds.content.dowjones.io/public/rss/mw_topstories"},
    {"id": "seekingalpha", "name": "Seeking Alpha, מבזקים", "source": "Seeking Alpha", "url": "https://seekingalpha.com/market_currents.xml"},
    {"id": "axios", "name": "Axios", "source": "Axios", "macro": True, "url": "https://api.axios.com/feed/"},
    {"id": "breakingdefense", "name": "Breaking Defense", "source": "Breaking Defense", "lead": True, "url": "https://breakingdefense.com/full-rss-feed/"},
    {"id": "defensescoop", "name": "DefenseScoop", "source": "DefenseScoop", "lead": True, "url": "https://defensescoop.com/feed/"},
    {"id": "defensenews", "name": "Defense News", "source": "Defense News", "lead": True,
     "url": "https://www.defensenews.com/arc/outboundfeeds/rss/category/industry/?outputType=xml"},
    {"id": "twz", "name": "The War Zone", "source": "The War Zone", "lead": True, "url": "https://www.twz.com/feed"},
    {"id": "pentagon", "name": "חוזי משרד ההגנה האמריקאי", "source": "U.S. Department of War", "quality": 1.0, "shape": "contracts",
     "url": "https://www.war.gov/DesktopModules/ArticleCS/RSS.ashx?ContentType=400&Site=945&max=10"},
]
LEAD = 260                   # letters of an article's opening in which a trade paper names the company it is about
HALTS_URL = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"
X_API = "https://api.x.com/2"
X_DAILY_POSTS = 150          # posts read a day at most; at X's price of half a cent a post that is under a dollar
X_PER_POLL = 5
X_RETRY_DAYS = 7             # an account X refused is left alone this long (each lookup is billed)
# law firms advertise for clients in press releases that name a ticker; they are not company news
AD_RE = re.compile(r"class action|investor alert|shareholder alert|investors? (?:are |is )?(?:encouraged|reminded|urged)|"
                   r"lead plaintiff|securities fraud|law (?:firm|offices)|on behalf of (?:investors|shareholders)|"
                   r"investigat(?:es|ion) (?:claims|on behalf)|deadline (?:alert|reminder)|recover (?:your )?losses", re.I)
EXCHANGE_RE = re.compile(r"\b(?:NASDAQ|NYSE(?:\s+American)?|AMEX)\s*:\s*([A-Z][A-Z.]{0,5})\b", re.I)
TAG_RE = re.compile(r"<[^>]+>")


def strip(text):
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", text or ""))).strip()


class SourceError(Exception):
    """A source that refused or failed. Carries a short code that is safe to publish: no URL, no key."""


def mentions(text, terms):
    """Is one of the terms in the text as a word of its own? "amd" must not match "Amdocs". A Hebrew term may
    carry the one- or two-letter prefixes Hebrew attaches to a name (ב, ל, ו, ה, מ, ש, כ)."""
    low = (text or "").lower()
    for t in terms:
        t = (t or "").lower().strip()
        if not t or t not in low:
            continue
        if re.search(r"[\u0590-\u05ff]", t):
            pat = r"(?<![\u0590-\u05ff])[ובלמהשכ]{0,2}" + re.escape(t) + r"(?![\u0590-\u05ff])"
        else:
            pat = r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])"
        if re.search(pat, low):
            return True
    return False


def tickers_in(text):
    """Tickers written the way press releases write them: "(Nasdaq: MRBK)", "NYSE: KTOS"."""
    return {m.upper() for m in EXCHANGE_RE.findall(text or "")}


def parse_feed(content):
    """Items of an RSS or Atom feed, newest as given: {title, summary, raw, url, at, tickers}."""
    import feedparser
    out, got = [], feedparser.parse(content)
    if not got.entries and not got.get("version"):       # a page that says "not here" or "are you human" with a 200
        raise SourceError("not a feed")
    for e in got.entries[:120]:
        pp = e.get("published_parsed") or e.get("updated_parsed")
        raw = e.get("summary") or ""
        if e.get("content"):
            raw = max([raw] + [c.get("value", "") for c in e["content"]], key=len)
        out.append({"title": strip(e.get("title", "")), "summary": strip(raw)[:600], "raw": raw, "url": e.get("link", ""),
                    "at": datetime(*pp[:6], tzinfo=timezone.utc) if pp else None,
                    "tickers": sorted({re.split(r"[:\s]", (t.get("term") or "").strip())[-1].upper()
                                       for t in e.get("tags", []) if "stock" in (t.get("scheme") or "").lower()}
                                      | tickers_in(e.get("title", "") + " " + strip(raw)))})
    return out


def fetch_feed(feed, get):
    r = call(get, feed["url"])
    items = [it for it in parse_feed(r.content) if not AD_RE.search(it["title"])]
    return contracts(items, get) if feed.get("shape") == "contracts" else items


AWARDED_RE = re.compile(r"\b(?:was|is|were|are|has been|have been)\s+(?:each\s+)?(?:being\s+)?awarded\b", re.I)
BREAK_RE = re.compile(r"<br\s*/?>|</p>|</div>|\n", re.I)


FIRM_RE = re.compile(r"\s*(?:and\s+)?(.+?\b(?:Inc|Incorporated|Corp|Corporation|Co|Company|LLC|Ltd|Limited|LP|LLP|Systems|Solutions|Industries|Technologies|Group)\b\.?)(?=\s*(?:,|$))")
SUM_RE = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)(?:\s*(million|billion))?", re.I)


def contract_title(who, said):
    """A headline out of the Pentagon's sentence: the firms without their towns, the sum in words, and what it is for."""
    firms = []
    for part in re.split(r";\s*", re.sub(r"\([^)]*\)", "", who)):
        m = FIRM_RE.match(part)
        firms.append((m.group(1) if m else re.sub(r"^\s*and\s+", "", part).split(",")[0]).strip(" ,*"))
    m, worth = SUM_RE.search(said), ""
    if m:
        v = float(m.group(1).replace(",", "")) * {"million": 1e6, "billion": 1e9}.get((m.group(2) or "").lower(), 1)
        worth = f" worth ${v / 1e9:.3g} billion" if v >= 1e9 else f" worth ${v / 1e6:.3g} million" if v >= 1e6 else ""
    tail = said[m.end():] if m else said
    what = re.search(r"\bcontract\b(.*)", tail)
    what = re.sub(r"^\W+", "", what.group(1)) if what else ""
    change = " change" if re.search(r"\bmodification\b", said[:200], re.I) else ""
    return clip_words(", ".join(dict.fromkeys(f for f in firms if f)) + f" awarded Pentagon contract{change}{worth}" + (f": {what}" if len(what) > 8 else ""), 230)


def contracts(items, get):
    """The Pentagon tells at five in the afternoon, New York time, of every contract above 7.5 million dollars: one article a
    day, a paragraph for a contract. Each becomes an item of its own; "who" is the part before "was awarded", the companies
    that got it. When the feed holds only the opening, the article itself is read."""
    out = []
    for it in items[:3]:
        raw = it["raw"]
        if len(AWARDED_RE.findall(raw)) < 2 and it["url"].startswith("https://"):
            raw = call(get, it["url"]).text
        for part in BREAK_RE.split(raw):
            text = strip(part)
            cut = AWARDED_RE.search(text)
            if not cut or cut.start() < 8 or len(text) < 90:
                continue
            first = re.split(r"(?<=[a-z0-9)])\.\s+(?=[A-Z])", text[cut.end():])[0].strip()
            out.append({"title": contract_title(text[:cut.start()], first), "summary": text[:600], "who": text[:cut.start()], "url": it["url"], "at": it["at"], "tickers": []})
    return out


def clip_words(text, n):
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",;") + "…"


HALT_WHY = {"T1": "החברה עומדת לפרסם הודעה חשובה", "T2": "החברה מפרסמת עכשיו הודעה חשובה", "T3": "הודעה פורסמה, ונקבעה שעה לחידוש המסחר",
            "T5": "הפסקה קצרה אחרי תנועה חדה", "T6": "פעילות חריגה במסחר", "T12": "הבורסה ביקשה מהחברה מידע נוסף",
            "LUDP": "הפסקה אוטומטית של כמה דקות אחרי תנועה חדה", "LUDS": "הפסקה אוטומטית אחרי תנועה חדה", "H10": "הרשות לניירות ערך האמריקאית השעתה את המסחר",
            "H11": "חשש רגולטורי", "M": "הפסקה אוטומטית אחרי תנועה חדה",
            "MWC1": "ירידה חדה בכל השוק: הבורסות עצרו", "MWC2": "ירידה חדה בכל השוק: הבורסות עצרו", "MWC3": "ירידה חדה בכל השוק: הבורסות נסגרו להיום"}


def halts(get):
    """Halts of trading in American stocks, as Nasdaq publishes them for all the exchanges there, newest first:
    {ticker, day, at, why (its code), back: when trading resumes, or None}."""
    import feedparser
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")

    def moment(day, hour):
        for shape in ("%m/%d/%Y %H:%M:%S.%f", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M"):
            try:
                return datetime.strptime(f"{day} {hour}", shape).replace(tzinfo=ny).astimezone(timezone.utc)
            except (TypeError, ValueError):
                continue
        return None
    out = []
    for e in feedparser.parse(call(get, HALTS_URL).content).entries:
        ticker = (e.get("ndaq_issuesymbol") or e.get("title") or "").strip().upper()
        at = moment((e.get("ndaq_haltdate") or "").strip(), (e.get("ndaq_halttime") or "").strip())
        if ticker and at:
            out.append({"ticker": ticker, "at": at, "why": (e.get("ndaq_reasoncode") or "").strip().upper(),
                        "back": moment((e.get("ndaq_resumptiondate") or "").strip(), (e.get("ndaq_resumptiontradetime") or "").strip())})
    return sorted(out, key=lambda h: h["at"], reverse=True)


def side_by_side(jobs, seconds):
    """Run the jobs at once, each in a thread of its own: {key: (result, None or its error, seconds)}. One that has not ended by
    then is left out and left alone: it may hold its thread, and not the scan. The time limit of a request does not see to that,
    for it counts only the silence between two pieces of an answer: on Jan 2 2027 a site that refused the scanner let its answer
    drip and held one scan for fourteen minutes."""
    out, start = {}, time.monotonic()

    def work(key, job):
        try:
            got = (job(), None)
        except Exception as exc:
            got = (None, exc)
        out[key] = (*got, round(time.monotonic() - start, 1))
    threads = [threading.Thread(target=work, args=kv, daemon=True) for kv in jobs.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, start + seconds - time.monotonic()))
    return dict(out)


def call(get, url, **kw):
    """One request; anything but a 200 becomes a SourceError with a short, publishable code."""
    try:
        r = get(url, **kw)
    except Exception as exc:
        raise SourceError(type(exc).__name__) from None      # the message may hold the URL: keep the class only
    if r.status_code != 200:
        raise SourceError(f"HTTP {r.status_code}")
    return r


def finnhub_news(ticker, token, day_from, day_to, get):
    """Finnhub's news for one US ticker between two dates (ISO days)."""
    r = call(get, "https://finnhub.io/api/v1/company-news", headers={"X-Finnhub-Token": token},
             params={"symbol": ticker, "from": day_from, "to": day_to})
    out = []
    rows = [n for n in (r.json() or []) if isinstance(n, dict) and n.get("headline") and n.get("datetime")]
    for n in sorted(rows, key=lambda n: n["datetime"], reverse=True)[:40]:      # the newest, whatever order they came in
        out.append({"title": strip(n["headline"]), "summary": strip(n.get("summary", ""))[:600], "url": n.get("url", ""),
                    "source": n.get("source") or "Finnhub", "at": datetime.fromtimestamp(int(n["datetime"]), tz=timezone.utc)})
    return out


def post_time(text):
    """X writes a post's time as ISO ("2026-12-11T20:55:00.000Z"); older answers use "Wed Jan 06 18:40:40 +0000 2021"."""
    for parse in (lambda t: datetime.fromisoformat(t.replace("Z", "+00:00")), lambda t: datetime.strptime(t, "%a %b %d %H:%M:%S %z %Y")):
        try:
            return parse(text)
        except (TypeError, ValueError, AttributeError):
            continue
    return None


def x_posts(handle, book, token, get, today):
    """New posts of one account since the last look. book is the saved state: user ids, the last post seen per
    account, accounts X refused, and how many posts were read today (X bills each post read and each account
    lookup). Returns the posts; raises SourceError when X refuses, after noting it so it is not asked again soon."""
    head = {"Authorization": f"Bearer {token}"}
    if book.get("day") != today:
        book.update(day=today, used=0)
    key = handle.lower()
    bad = book.setdefault("bad", {})
    if book.get("used", 0) >= X_DAILY_POSTS or (bad.get(key) and bad[key]["until"] > today):
        return []
    ids = book.setdefault("ids", {})
    try:
        if key not in ids:
            d = (call(get, f"{X_API}/users/by/username/{handle}", headers=head).json() or {}).get("data") or {}
            if not d.get("id"):
                raise SourceError("no such account")
            ids[key] = {"id": d["id"], "name": d.get("name", handle)}
        params = {"max_results": X_PER_POLL, "exclude": "retweets,replies", "tweet.fields": "created_at"}
        since = book.setdefault("since", {}).get(key)
        if since:
            params["since_id"] = since
        posts = (call(get, f"{X_API}/users/{ids[key]['id']}/tweets", headers=head, params=params).json() or {}).get("data") or []
    except SourceError as exc:
        if str(exc) in ("no such account", "HTTP 404", "HTTP 400"):     # this account, not the token or the service
            until = (datetime.fromisoformat(today) + timedelta(days=X_RETRY_DAYS)).date().isoformat()
            bad[key] = {"why": str(exc), "until": until}
        raise
    bad.pop(key, None)
    book["used"] = book.get("used", 0) + len(posts)
    if posts:
        book["since"][key] = max(posts, key=lambda p: int(p["id"]))["id"]
    out = []
    for p in posts:
        text = strip(p.get("text", ""))
        if len(text) < 25:
            continue
        out.append({"title": text[:240], "summary": text, "url": f"https://x.com/{handle}/status/{p['id']}",
                    "source": f"X @{handle}", "name": ids[key]["name"],
                    "at": post_time(p.get("created_at"))})
    return out
