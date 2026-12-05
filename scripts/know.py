"""
know.py — builds the Should Know tab.

Part A (General): one fresh item per topic (money basics, taxes, consumer
rights, AI, NJ laws), taken from the feeds in sources.yaml.

Part B (Money & Markets), all free, no keys:
  * Metal prices: gold-api.com (free public API). It only gives today's price,
    so we record one price each morning in state/know.json; changes and the
    30-day chart are built from those records (they fill in over time).
  * Fed rate: New York Fed's public rates API. Inflation + unemployment:
    the Bureau of Labor Statistics public API. 10-year yield: U.S. Treasury.
  * Calendar: the Fed's FOMC meeting page. CPI/jobs dates are estimates
    (BLS blocks automated access to its schedule), clearly labeled as such.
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

PLAIN_HEADERS = {"User-Agent": "PersonalDailyPaper/1.0 (personal RSS/data reader)", "Accept": "*/*"}




def get(url, headers=None):
    import urllib.request
    req = urllib.request.Request(url, headers=headers or PLAIN_HEADERS)
    with urllib.request.urlopen(req, timeout=build.FETCH_TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def post(url, payload):
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={**PLAIN_HEADERS, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=build.FETCH_TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def record(health, section, name, url, ok, items=0, error=None, note=None):
    health.append(dict(tab="Should Know", section=section, name=name, url=url, ok=ok, items=items,
                       error=error, note=note, checked=build.now_eastern().isoformat(timespec="minutes")))


# ---------------------------------------------------------------------------
# Prices (gold-api.com) — we keep our own daily history
# ---------------------------------------------------------------------------

def metal_price(symbol):
    url = f"https://api.gold-api.com/price/{symbol}"
    return float(json.loads(get(url, headers=PLAIN_HEADERS))["price"]), url


def summarize_history(history, today):
    """Price, change since the previous recorded morning, change over ~a week, last 30 records."""
    if not history:
        return None
    price = history[-1][1]
    out = dict(price=price, asof=history[-1][0], source="gold-api.com",
               series=history[-30:], day=None, day_pct=None, week=None, week_pct=None)
    if len(history) >= 2 and (today - date.fromisoformat(history[-2][0])).days <= 4:
        prev = history[-2][1]
        out.update(day=round(price - prev, 4), day_pct=round((price / prev - 1) * 100, 2))
    week_ago = [h for h in history if date.fromisoformat(h[0]) <= today - timedelta(days=7)]
    if week_ago and (today - date.fromisoformat(week_ago[-1][0])).days <= 10:
        old = week_ago[-1][1]
        out.update(week=round(price - old, 4), week_pct=round((price / old - 1) * 100, 2))
    return out


# ---------------------------------------------------------------------------
# Economy numbers: NY Fed (rate), BLS (inflation, unemployment), Treasury (yield)
# ---------------------------------------------------------------------------

def fed_rate():
    url = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json"
    r = json.loads(get(url, headers=PLAIN_HEADERS))["refRates"][0]
    lo, hi = r.get("targetRateFrom"), r.get("targetRateTo")
    value = f"{lo:.2f}–{hi:.2f}" if lo is not None and hi is not None else f"{r['percentRate']:.2f}"
    return dict(name="Fed interest rate (target range)", value=value, suffix="%", asof=r["effectiveDate"]), url


def bls_numbers():
    """CPI (all items) and the unemployment rate in one request to the BLS public API (v1, no key)."""
    url = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
    data = json.loads(post(url, {"seriesid": ["CUUR0000SA0", "LNS14000000"]}))
    if data.get("status") != "REQUEST_SUCCEEDED":
        raise ValueError("; ".join(data.get("message", [])) or data.get("status"))
    def usable(d):
        try:
            float(d["value"]); return d["period"].startswith("M") and d["period"] != "M13"
        except ValueError:
            return False                 # "-" = no data that month
    series = {x["seriesID"]: [d for d in x["data"] if usable(d)] for x in data["Results"]["series"]}
    out = []
    cpi = series["CUUR0000SA0"]          # newest first
    # Use the newest month whose same month a year earlier also has data
    # (some months are missing, e.g. a government shutdown can skip one).
    by_month = {(int(d["year"]), d["period"]): d for d in cpi}
    latest, year_ago = next((d, by_month[(int(d["year"]) - 1, d["period"])]) for d in cpi
                            if (int(d["year"]) - 1, d["period"]) in by_month)
    out.append(dict(name="Inflation (prices vs. a year ago)",
                    value=round((float(latest["value"]) / float(year_ago["value"]) - 1) * 100, 1),
                    suffix="%", asof=f"{latest['year']}-{latest['period'][1:]}-01"))
    un = series["LNS14000000"][0]
    out.append(dict(name="Unemployment rate", value=float(un["value"]), suffix="%",
                    asof=f"{un['year']}-{un['period'][1:]}-01"))
    return out, url


def ten_year_yield(today):
    url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
           f"{today.year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={today.year}&page&_format=csv")
    rows = list(csv.DictReader(io.StringIO(get(url, headers=PLAIN_HEADERS))))
    if len(rows) < 2:
        raise ValueError("not enough rows")
    latest, prev = rows[0], rows[1]       # newest first
    d = datetime.strptime(latest["Date"], "%m/%d/%Y").date().isoformat()
    v, pv = float(latest["10 Yr"]), float(prev["10 Yr"])
    return dict(name="10-year Treasury yield", price=v, day=round(v - pv, 2), asof=d, is_yield=True), url


def estimated_release_dates(today):
    """
    BLS blocks automated access to its release calendar, so these are estimates:
    the jobs report usually comes out on the first Friday of the month, and the
    CPI report usually between the 10th and 15th. Labeled as estimates in the app.
    """
    out = []
    d = date(today.year, today.month, 1)
    for _ in range(3):
        first_friday = d + timedelta(days=(4 - d.weekday()) % 7)
        if first_friday.month == 1 and first_friday.day == 1:
            first_friday += timedelta(days=7)       # New Year's Day: it moves a week later
        if first_friday > today:
            out.append(dict(date=first_friday.isoformat(), label="Jobs report",
                            note="Estimate: usually the first Friday of the month, 8:30 AM ET. Tap for the official date.",
                            url="https://www.bls.gov/schedule/news_release/empsit.htm"))
            break
        d = (d + timedelta(days=32)).replace(day=1)
    out.append(dict(date=None, label="CPI inflation report",
                    note="Usually between the 10th and 15th of the month, 8:30 AM ET. Tap for the official date.",
                    url="https://www.bls.gov/schedule/news_release/cpi.htm"))
    return out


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


# ---------------------------------------------------------------------------
# Headlines and Part A
# ---------------------------------------------------------------------------

PRICE_WORDS = ["price", "prices", "rally", "rallies", "falls", "fall", "rises", "rise", "ounce", "demand",
               "market", "futures", "gain", "gains", "retreat", "retreats", "slips", "jumps", "drops", "high", "low",
               "haven", "Fed", "dollar", "rate"]


def headlines(feeds, rules, state, health, section, count, max_age_days=3, must=None, must_also=None):
    """Top grouped stories from some feeds, never repeating ones shown before."""
    articles = []
    for f in feeds:
        parsed, error = build.fetch_feed(f["url"])
        items = build.articles_from_feed(f, parsed, section, rules) if parsed else []
        record(health, section, f["name"], f["url"], parsed is not None, len(items), error)
        articles.extend(items)
    if must:
        articles = [a for a in articles if build.mentions(a["title"], must)]
    if must_also:
        articles = [a for a in articles if build.mentions(a["title"], must_also)]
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

    # Metals: today's price (recorded into our own history) + headlines
    result["metals"] = []
    state.setdefault("prices", {})
    for m in cfg.get("metals", []):
        hist = state["prices"].setdefault(m["id"], [])
        try:
            price, url = metal_price(m["symbol"])
            hist[:] = [h for h in hist if h[0] != today.isoformat()] + [[today.isoformat(), round(price, 4)]]
            del hist[:-400]                                  # keep about a year
            record(health, "Prices", m["name"], url, True, len(hist), note=f"{len(hist)} days recorded")
        except Exception as exc:
            record(health, "Prices", m["name"], f"gold-api.com {m['symbol']}", False, 0,
                   f"{type(exc).__name__}: {str(exc)[:100]}")
        summary = summarize_history(hist, today) if hist and hist[-1][0] == today.isoformat() else None
        entry = dict(id=m["id"], name=m["name"], unit=m.get("unit", ""), symbol=m["symbol"],
                     price=summary, history=hist[-40:])   # history lets the app compute live changes
        if m.get("headlines"):
            hl = headlines([dict(name=f"{m['name']} news (via Google News)", url=m["headlines"])],
                           rules, state, health, m["name"], 3, must=[m["name"]], must_also=PRICE_WORDS)
            for s_ in hl:
                state["urls"].update({u: today.isoformat() for u in s_["urls"]})
            shown += hl
            entry["headlines"] = [public(s_) for s_ in hl]
        result["metals"].append(entry)

    groups = (("other_metals", "other_metals_headlines", 3, "Other metals", None),
              ("economy", "economy_headlines", 4, "Economy & the Fed", cfg.get("economy_must_mention")),
              ("markets", "markets_headlines", 2, "Markets", None))
    for key, feeds_key, n, section, must in groups:
        hl = headlines(cfg.get(feeds_key, []), rules, state, health, section, n, must=must)
        for s in hl:
            state["urls"].update({u: today.isoformat() for u in s["urls"]})
        shown += hl
        result[key + "_headlines"] = [public(s) for s in hl]

    # Economy numbers
    result["economy_numbers"] = []
    try:
        n, url = fed_rate()
        result["economy_numbers"].append(n)
        record(health, "Economy numbers", "Fed rate (New York Fed)", url, True, 1)
    except Exception as exc:
        record(health, "Economy numbers", "Fed rate (New York Fed)", "markets.newyorkfed.org", False, 0, f"{type(exc).__name__}: {str(exc)[:100]}")
    try:
        nums, url = bls_numbers()
        result["economy_numbers"] += nums
        record(health, "Economy numbers", "Inflation + unemployment (BLS)", url, True, len(nums))
    except Exception as exc:
        record(health, "Economy numbers", "Inflation + unemployment (BLS)", "api.bls.gov", False, 0, f"{type(exc).__name__}: {str(exc)[:100]}")

    # Calendar
    cal = []
    try:
        (d, label), url = next_fomc(today)
        cal.append(dict(date=d.isoformat(), label="Fed interest-rate decision",
                        note=f"Meeting {label}; decision announced 2 PM ET on the last day", url=url))
        record(health, "Calendar", "Fed meeting dates", url, True, 1)
    except Exception as exc:
        cal.append(dict(date=None, label="Fed interest-rate decision", note="Date unavailable today — tap for the Fed's calendar",
                        url="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"))
        record(health, "Calendar", "Fed meeting dates", "federalreserve.gov", False, 0, f"{type(exc).__name__}: {str(exc)[:100]}")
    cal += estimated_release_dates(today)
    result["calendar"] = sorted(cal, key=lambda c: c["date"] or "9999")

    # Broader markets: the 10-year Treasury yield + a couple of headlines (above)
    result["indices"] = []
    try:
        y, url = ten_year_yield(today)
        result["indices"].append(y)
        record(health, "Markets", "10-year Treasury yield", url, True, 1)
    except Exception as exc:
        record(health, "Markets", "10-year Treasury yield", "home.treasury.gov", False, 0, f"{type(exc).__name__}: {str(exc)[:100]}")

    for s in general:
        state["urls"].update({u: today.isoformat() for u in s["urls"]})
    cutoff = (today - timedelta(days=60)).isoformat()
    state["urls"] = {u: d for u, d in state["urls"].items() if d >= cutoff}

    build.save_json(OUT_FILE, result)
    build.save_json(STATE_FILE, state)
    print(f"Should Know written: {len(general)} general, "
          f"{sum(1 for m in result['metals'] if m['price'])}/{len(result['metals'])} prices, "
          f"{len(result['economy_numbers'])} economy numbers, {len(result['calendar'])} calendar dates")
