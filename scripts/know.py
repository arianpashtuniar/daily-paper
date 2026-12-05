"""
know.py — builds the Should Know tab.

Part A (General): one fresh item per topic (money basics, taxes, consumer
rights, AI, NJ laws), taken from the feeds in sources.yaml.

Part B (Money & Markets), all free, no keys:
  * Metal prices + 30-day history: Yahoo Finance public chart data
    (falls back to Stooq if Yahoo refuses).
  * Fed rate, inflation, unemployment: FRED (St. Louis Fed) CSV downloads.
  * Calendar: the Fed's FOMC meeting page and the BLS release calendar.
  * Headlines: RSS feeds, grouped and de-duplicated like the News tab.

Information only. Nothing here recommends buying or selling anything.
"""

import csv
import io
import json
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import build

STATE_FILE = build.STATE_DIR / "know.json"
OUT_FILE = build.DATA_DIR / "know.json"

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
                  "(KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Accept": "text/html,application/json,text/calendar,text/csv,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

STOOQ = {"GC=F": "xauusd", "SI=F": "xagusd", "PL=F": "xptusd", "HG=F": "hg.f",
         "^GSPC": "^spx", "^DJI": "^dji", "^IXIC": "^ndq"}


def get(url, headers=None):
    import urllib.request
    req = urllib.request.Request(url, headers=headers or BROWSER_HEADERS)
    with urllib.request.urlopen(req, timeout=build.FETCH_TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def record(health, section, name, url, ok, items=0, error=None, note=None):
    health.append(dict(tab="Should Know", section=section, name=name, url=url, ok=ok, items=items,
                       error=error, note=note, checked=build.now_eastern().isoformat(timespec="minutes")))


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------

def yahoo_history(symbol):
    """Daily closes for ~3 months: list of (YYYY-MM-DD, close), plus the latest price."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(symbol)
           + "?range=3mo&interval=1d")
    data = json.loads(get(url))["chart"]["result"][0]
    closes = data["indicators"]["quote"][0]["close"]
    series = [(datetime.fromtimestamp(t, timezone.utc).date().isoformat(), round(c, 4))
              for t, c in zip(data["timestamp"], closes) if c is not None]
    meta = data["meta"]
    latest = meta.get("regularMarketPrice")
    if latest is not None and series:
        market_day = datetime.fromtimestamp(meta.get("regularMarketTime", 0), timezone.utc).date().isoformat()
        if series[-1][0] == market_day:
            series[-1] = (market_day, round(latest, 4))
        elif market_day > series[-1][0]:
            series.append((market_day, round(latest, 4)))
    return series, url


def stooq_history(symbol):
    code = STOOQ.get(symbol)
    if not code:
        raise ValueError("no Stooq fallback")
    url = f"https://stooq.com/q/d/l/?s={urllib.parse.quote(code)}&i=d"
    rows = list(csv.DictReader(io.StringIO(get(url))))
    if not rows or "Close" not in rows[0]:
        raise ValueError("Stooq returned no data")
    cutoff = (date.today() - timedelta(days=95)).isoformat()
    return [(r["Date"], float(r["Close"])) for r in rows if r["Date"] >= cutoff and r["Close"]], url


def price_summary(symbol):
    """Price, daily change, weekly change and the last 30 days, from Yahoo or Stooq."""
    errors = []
    for source, fn in (("Yahoo Finance", yahoo_history), ("Stooq", stooq_history)):
        try:
            series, url = fn(symbol)
            if len(series) < 6:
                raise ValueError("not enough history")
            price, prev, week = series[-1][1], series[-2][1], series[-6][1]
            return dict(
                price=price, asof=series[-1][0], source=source, url=url,
                day=round(price - prev, 4), day_pct=round((price / prev - 1) * 100, 2),
                week=round(price - week, 4), week_pct=round((price / week - 1) * 100, 2),
                series=series[-30:],
            ), None
        except Exception as exc:
            errors.append(f"{source}: {type(exc).__name__} {str(exc)[:80]}")
    return None, " · ".join(errors)


# ---------------------------------------------------------------------------
# Economy numbers (FRED) and calendar (Fed + BLS)
# ---------------------------------------------------------------------------

def fred_number(series_id, kind):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    rows = [r for r in csv.reader(io.StringIO(get(url)))][1:]
    rows = [(d, float(v)) for d, v in rows if v not in (".", "")]
    if kind == "yoy":
        d, v = rows[-1]
        return round((v / rows[-13][1] - 1) * 100, 1), d, url
    d, v = rows[-1]
    return round(v, 2), d, url


MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"], start=1)}
SHORT = {m[:3]: i for m, i in MONTHS.items()}


def next_fomc(today):
    """Next Fed meeting (the decision comes on its last day), read from the Fed's own page."""
    url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    page = get(url)
    meetings = []
    # The page has one panel per year: "<a ...>2027 FOMC Meetings</a>" followed by rows.
    for year_match in re.finditer(r"(\d{4}) FOMC Meetings", page):
        year = int(year_match.group(1))
        nxt = re.search(r"\d{4} FOMC Meetings", page[year_match.end():])
        chunk = page[year_match.end(): year_match.end() + nxt.start() if nxt else len(page)]
        months = re.findall(r'fomc-meeting__month[^>]*>\s*(?:<strong>)?([A-Za-z/]+)', chunk)
        days = re.findall(r'fomc-meeting__date[^>]*>\s*([\d\-\*]+)', chunk)
        for mon, day in zip(months, days):
            end_mon = mon.split("/")[-1]
            m = MONTHS.get(end_mon) or SHORT.get(end_mon[:3])
            last_day = re.findall(r"\d+", day)
            if m and last_day:
                meetings.append((date(year, m, int(last_day[-1])), f"{mon} {day.strip('*')}"))
    upcoming = sorted(x for x in meetings if x[0] >= today)
    if not upcoming:
        raise ValueError("couldn't find upcoming meetings on the page")
    return upcoming[0], url


def next_bls(today):
    """Next CPI (inflation) and jobs report dates, from the BLS release calendar."""
    url = "https://www.bls.gov/schedule/news_release/bls.ics"
    text = get(url)
    found = {}
    for event in text.split("BEGIN:VEVENT")[1:]:
        summary = re.search(r"SUMMARY[^:]*:(.*)", event)
        start = re.search(r"DTSTART[^:]*:(\d{8})", event)
        if not summary or not start:
            continue
        s = summary.group(1).strip()
        d = datetime.strptime(start.group(1), "%Y%m%d").date()
        for key, label in (("Consumer Price Index", "CPI inflation report"),
                           ("Employment Situation", "Jobs report")):
            if s.startswith(key) and d >= today and (key not in found or d < found[key][0]):
                found[key] = (d, label)
    if not found:
        raise ValueError("no upcoming CPI/jobs dates in calendar")
    return list(found.values()), url


# ---------------------------------------------------------------------------
# Headlines and Part A
# ---------------------------------------------------------------------------

def headlines(feeds, rules, state, health, section, count, max_age_days=3):
    """Top grouped stories from some feeds, never repeating ones shown before."""
    articles = []
    for f in feeds:
        parsed, error = build.fetch_feed(f["url"])
        items = build.articles_from_feed(f, parsed, section, rules) if parsed else []
        record(health, section, f["name"], f["url"], parsed is not None, len(items), error)
        articles.extend(items)
    stories = [s for s in (build.summarize_story(c, rules, timedelta(days=max_age_days))
                           for c in build.cluster(articles)) if s]
    picked = []
    for s in sorted(stories, key=lambda s: -s["score"]):
        if len(picked) >= count:
            break
        if any(u in state["urls"] for u in s["urls"]):
            continue
        if any(build.same_story(s["words"], p["words"]) for p in picked):
            continue
        picked.append(s)
    return picked


def general_items(cfg, rules, state, health):
    out = []
    for topic in cfg.get("general", []):
        articles = []
        for f in topic["feeds"]:
            parsed, error = build.fetch_feed(f["url"])
            items = build.articles_from_feed(f, parsed, "general", rules) if parsed else []
            record(health, f"General — {topic['topic']}", f["name"], f["url"], parsed is not None, len(items), error)
            articles.extend(items)
        must = topic.get("must_mention")
        if must:
            articles = [a for a in articles if build.mentions(a["title"] + " " + a["desc"], must)]
        stories = [s for s in (build.summarize_story(c, rules, timedelta(days=14))
                               for c in build.cluster(articles)) if s]
        # Newest first; skip anything already shown.
        stories.sort(key=lambda s: s["time"] or "", reverse=True)
        for s in stories:
            if not any(u in state["urls"] for u in s["urls"]):
                s["topic"] = topic["topic"]
                out.append(s)
                break
    return out


def public(s):
    item = build.public(s)
    if s.get("topic"):
        item["topic"] = s["topic"]
    return item


# ---------------------------------------------------------------------------
# Main entry point (called from build.py's morning edition)
# ---------------------------------------------------------------------------

def build_know(config, rules, health):
    cfg = config.get("should_know")
    if not cfg:
        return
    today = build.now_eastern().date()
    print("Should Know tab…")
    state = build.load_json(STATE_FILE, {})
    state.setdefault("urls", {})
    # Rebuilding today's edition: forget today's picks first.
    state["urls"] = {u: d for u, d in state["urls"].items() if d != today.isoformat()}

    result = dict(edition=today.isoformat(), generated=build.now_eastern().isoformat(timespec="minutes"))
    shown = []

    # Part A
    general = general_items(cfg, rules, state, health)
    shown += general
    result["general"] = [public(s) for s in general]

    # Metals: prices + headlines
    result["metals"] = []
    for m in cfg.get("metals", []):
        summary, error = price_summary(m["symbol"])
        record(health, "Prices", m["name"], f"Yahoo Finance {m['symbol']}", summary is not None,
               len(summary["series"]) if summary else 0, error,
               note=f"from {summary['source']}" if summary else None)
        entry = dict(id=m["id"], name=m["name"], unit=m.get("unit", ""), price=summary)
        if m.get("headlines"):
            hl = headlines([dict(name=f"{m['name']} news (via Google News)", url=m["headlines"])],
                           rules, state, health, m["name"], 3)
            for s in hl:
                state["urls"].update({u: today.isoformat() for u in s["urls"]})
            shown += hl
            entry["headlines"] = [public(s) for s in hl]
        result["metals"].append(entry)

    for key, feeds_key, n in (("other_metals", "other_metals_headlines", 3),
                              ("economy", "economy_headlines", 4)):
        hl = headlines(cfg.get(feeds_key, []), rules, state, health,
                       "Other metals" if key == "other_metals" else "Economy & the Fed", n)
        for s in hl:
            state["urls"].update({u: today.isoformat() for u in s["urls"]})
        shown += hl
        result[key + "_headlines"] = [public(s) for s in hl]

    # Economy numbers
    result["economy_numbers"] = []
    for n in cfg.get("economy_numbers", []):
        try:
            value, asof, url = fred_number(n["id"], n.get("kind", "level"))
            result["economy_numbers"].append(dict(name=n["name"], value=value, suffix=n.get("suffix", ""), asof=asof))
            record(health, "Economy numbers", n["name"], url, True, 1)
        except Exception as exc:
            record(health, "Economy numbers", n["name"], f"FRED {n['id']}", False, 0, f"{type(exc).__name__}: {str(exc)[:100]}")

    # Calendar
    cal = []
    try:
        (d, label), url = next_fomc(today)
        cal.append(dict(date=d.isoformat(), label="Fed interest-rate decision",
                        note=f"Meeting {label}; decision announced 2 PM ET on the last day", url=url))
        record(health, "Calendar", "Fed meeting dates", url, True, 1)
    except Exception as exc:
        cal.append(dict(date=None, label="Fed interest-rate decision", note="Date unavailable today — see the Fed's calendar",
                        url="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"))
        record(health, "Calendar", "Fed meeting dates", "federalreserve.gov", False, 0, f"{type(exc).__name__}: {str(exc)[:100]}")
    try:
        events, url = next_bls(today)
        for d, label in events:
            cal.append(dict(date=d.isoformat(), label=label, note="Released 8:30 AM ET",
                            url="https://www.bls.gov/schedule/news_release/"))
        record(health, "Calendar", "BLS release dates (CPI, jobs)", url, True, len(events))
    except Exception as exc:
        for label, page in (("CPI inflation report", "cpi"), ("Jobs report", "empsit")):
            cal.append(dict(date=None, label=label, note="Date unavailable today — see the BLS schedule",
                            url=f"https://www.bls.gov/schedule/news_release/{page}.htm"))
        record(health, "Calendar", "BLS release dates (CPI, jobs)", "bls.gov", False, 0, f"{type(exc).__name__}: {str(exc)[:100]}")
    result["calendar"] = sorted(cal, key=lambda c: c["date"] or "9999")

    # Broader markets
    result["indices"] = []
    for ix in cfg.get("indices", []):
        summary, error = price_summary(ix["symbol"])
        record(health, "Markets", ix["name"], f"Yahoo Finance {ix['symbol']}", summary is not None, 1 if summary else 0, error)
        if summary:
            result["indices"].append(dict(name=ix["name"], price=summary["price"], day=summary["day"],
                                          day_pct=summary["day_pct"], asof=summary["asof"],
                                          is_yield=bool(ix.get("is_yield"))))

    for s in general:
        state["urls"].update({u: today.isoformat() for u in s["urls"]})
    cutoff = (today - timedelta(days=60)).isoformat()
    state["urls"] = {u: d for u, d in state["urls"].items() if d >= cutoff}

    build.save_json(OUT_FILE, result)
    build.save_json(STATE_FILE, state)
    print(f"Should Know written: {len(general)} general, "
          f"{sum(1 for m in result['metals'] if m['price'])}/{len(result['metals'])} prices, "
          f"{len(result['economy_numbers'])} economy numbers, {len(result['calendar'])} calendar dates")
