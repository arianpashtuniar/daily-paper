"""
probe.py — one-off check of official, free, public data sources.
Run by the "Test sources" workflow. Nothing here is used by the app.
"""
import time, urllib.request

H = {"User-Agent": "PersonalDailyPaper/1.0 (personal RSS/data reader)", "Accept": "*/*"}

def try_url(label, url, timeout=45):
    t = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
        print(f"OK   {label} [{r.status}, {len(body)} bytes, {time.time()-t:.1f}s] {body[:220]!r}")
    except Exception as e:
        print(f"FAIL {label} [{time.time()-t:.1f}s] {type(e).__name__}: {str(e)[:150]}")

# Metal prices: gold-api.com is a free public API (no key)
for sym in ("XAU", "XAG", "XPT", "HG"):
    try_url(f"gold-api {sym}", f"https://api.gold-api.com/price/{sym}")
# Economy numbers and market context: official government data
try_url("FRED csv UNRATE", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=UNRATE")
try_url("FRED csv SP500", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500")
try_url("BLS public API v1 (unemployment)", "https://api.bls.gov/publicAPI/v1/timeseries/data/LNS14000000")
try_url("Treasury daily yields", "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv")
# Release calendar
try_url("BLS release calendar (ics)", "https://www.bls.gov/schedule/news_release/bls.ics")
# Consumer protection feeds
try_url("FTC consumer protection press", "https://www.ftc.gov/feeds/press-release-consumer-protection.xml")
try_url("FTC consumer alerts", "https://consumer.ftc.gov/blog/gd-rss.xml")
