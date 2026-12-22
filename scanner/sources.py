"""More places to hear news first, each read in its own format and handed on as plain items:
{title, summary, source, url, at}.

- news feeds read whole (not searched): Globes' market section and company press releases on PR Newswire,
- Finnhub's company news for US tickers (needs a free key, FINNHUB_API_KEY),
- posts by companies and their leaders on X (needs a paid token, X_BEARER_TOKEN; X charges per post read).

A key never travels in a URL (URLs end up in error messages); errors are reported as a short code only.

Every function takes the HTTP getter as an argument, so the tests can feed it canned answers.
"""
import html
import re
from datetime import datetime, timedelta, timezone

FEEDS = [
    {"id": "globes", "name": "גלובס שוק ההון", "source": "גלובס", "quality": 1.0,
     "url": "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=585"},
    # TheMarker's feed of all its articles, for the Tel Aviv companies (a second Hebrew paper read whole). A feed
    # directory listed it as publishing on Dec 22; whether it answers the scanner shows in the status row, and a
    # feed that refuses is reported there and costs nothing else.
    {"id": "themarker", "name": "דה מרקר", "source": "TheMarker", "quality": 1.0,
     "url": "https://www.themarker.com/srv/tm-all-articles"},
    # GlobeNewswire's feed answered HTTP 403 to the scanner on every day from Dec 12 to Dec 21 and was removed;
    # PR Newswire is the wire that answers (the all-releases feed listed on its own RSS page)
    {"id": "prnewswire", "name": "הודעות לעיתונות (PR Newswire)", "source": "PR Newswire", "quality": 0.9, "tickers": True,
     "url": "https://www.prnewswire.com/rss/news-releases-list.rss"},
]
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
    out = []
    for e in feedparser.parse(content).entries[:120]:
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
    return [it for it in parse_feed(r.content) if not AD_RE.search(it["title"])]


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
