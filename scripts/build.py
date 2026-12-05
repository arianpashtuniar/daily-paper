"""
build.py — makes the daily edition of your newspaper.

GitHub runs this script on a schedule (see .github/workflows/update.yml).
It reads sources.yaml, downloads every RSS feed, and writes:

    site/data/news.json     today's News tab (what the app shows)
    site/data/sources.json  a health report: which feeds worked and which failed
    state/history.json      everything already shown, so nothing repeats

Two modes:
    morning  build a brand-new edition (runs at 6 AM Eastern)
    check    light daytime check: only add MAJOR stories (many outlets at once),
             marked "New since this morning"
    auto     (default) decide by the current Eastern time

No AI is used anywhere: descriptions are the first sentence of the outlet's own
feed text, trimmed.
"""

import argparse
import hashlib
import html
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import feedparser
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "sources.yaml"
DATA_DIR = ROOT / "site" / "data"
STATE_DIR = ROOT / "state"
HISTORY_FILE = STATE_DIR / "history.json"
NEWS_FILE = DATA_DIR / "news.json"
HEALTH_FILE = DATA_DIR / "sources.json"

EASTERN = ZoneInfo("America/New_York")
USER_AGENT = "Mozilla/5.0 (compatible; PersonalDailyPaper/1.0; RSS reader)"
FETCH_TIMEOUT = 20  # seconds per feed
HISTORY_DAYS = 30   # forget shown items after this many days

# Small words that don't help decide whether two headlines are the same story.
STOPWORDS = set("""
a an the and or but of in on at to for from by with as is are was were be been
it its this that these those after before over under into about amid says said
new news how why what who will would could can may might not no than then up out
more most his her their our your they he she we you i us vs report live updates
""".split())


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def now_eastern():
    return datetime.now(EASTERN)


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def strip_html(text):
    """Remove HTML tags and decode things like &amp; into plain text."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def first_sentence(text, limit=220):
    """Return the first sentence of a feed's description, trimmed to `limit` characters."""
    text = strip_html(text)
    if not text:
        return ""
    # Drop common feed junk like "The post X appeared first on Y."
    text = re.sub(r"The post .* appeared first on .*$", "", text).strip()
    text = re.sub(r"\[?(…|\.\.\.)\]?$", "", text).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])", text)
    sentence = parts[0].strip() if parts else text
    if len(sentence) > limit:
        sentence = sentence[: limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return sentence


def stem(word):
    """Crude word ending trimmer, so 'released' and 'release' count as the same word."""
    for ending in ("'s", "ing", "ed", "es", "s", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def words(title):
    """
    The meaningful words in a headline, used to spot the same story twice.
    Names (capitalized words in the middle of a normal headline, like
    'Princeton' or 'ICE') are also stored with a '^' in front, because two
    headlines sharing several names are usually the same story.
    """
    raw = re.findall(r"[A-Za-z0-9']+", title)
    result = {stem(t.lower().strip("'")) for t in raw
              if len(t) > 2 and t.lower() not in STOPWORDS}
    # Skip name-detection for Headlines Written Like This (every word capitalized).
    capitalized = [t for t in raw[1:] if t[0].isupper()]
    if raw and len(capitalized) <= 0.5 * len(raw[1:]):
        result |= {"^" + stem(t.lower()) for t in capitalized
                   if len(t) > 2 and t.lower() not in STOPWORDS}
    return result


def same_story(words_a, words_b):
    """True if two headlines are probably about the same story."""
    plain_a = {w for w in words_a if not w.startswith("^")}
    plain_b = {w for w in words_b if not w.startswith("^")}
    if not plain_a or not plain_b:
        return False
    shared = len(plain_a & plain_b)
    jaccard = shared / len(plain_a | plain_b)
    overlap = shared / min(len(plain_a), len(plain_b))
    if jaccard >= 0.4 or (overlap >= 0.75 and min(len(plain_a), len(plain_b)) >= 4):
        return True
    # Different wording, same story: 3+ shared words, including 2+ shared names.
    # A shared word counts as a name if it's capitalized in EITHER headline.
    names = {w[1:] for w in (words_a | words_b) if w.startswith("^")}
    shared_names = len((plain_a & plain_b) & names)
    return shared >= 3 and shared_names >= 2 and jaccard >= 0.2


def domain_of(url):
    host = urlparse(url or "").netloc.lower()
    return host[4:] if host.startswith("www.") else host


def make_id(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Blocklist and trust
# ---------------------------------------------------------------------------

def mentions(text, keywords):
    """True if `text` contains any keyword as a whole word/phrase (ignores capitals)."""
    for kw in keywords:
        if re.search(r"(?<![A-Za-z])" + re.escape(str(kw)) + r"(?![A-Za-z])", text, flags=re.I):
            return True
    return False


class Rules:
    def __init__(self, config):
        self.block = [str(b).lower().strip() for b in config.get("blocklist", [])]
        self.skip = config.get("news", {}).get("skip_keywords", []) or []
        self.trust = {k.lower(): v for k, v in (config.get("trust") or {}).items()}
        self.paywall = [str(b).lower().strip() for b in config.get("paywalled", [])]

    def is_blocked(self, outlet, *urls):
        name = (outlet or "").lower()
        domains = [domain_of(u) for u in urls if u]
        for rule in self.block:
            if "." in rule:  # looks like a web address
                if any(d == rule or d.endswith("." + rule) for d in domains):
                    return True
            elif rule and rule in name:
                return True
        return False

    def is_paywalled(self, outlet, url=""):
        """True for outlets that usually lock articles behind a subscription."""
        name = (outlet or "").lower()
        domain = domain_of(url) if url else ""
        for rule in self.paywall:
            if "." in rule:
                if domain == rule or domain.endswith("." + rule) or name == rule:
                    return True
            elif rule and rule in name:
                return True
        return False

    def trust_of(self, outlet):
        name = (outlet or "").lower()
        best = 1
        for key, value in self.trust.items():
            if key in name or name in key:
                best = max(best, value)
        return best


# ---------------------------------------------------------------------------
# Fetching feeds
# ---------------------------------------------------------------------------

HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5",
}
GOOGLE_PAUSE = 3  # seconds between Google News requests, so Google doesn't block us


def fetch_feed(url):
    """Download one feed. Returns (parsed_feed, error_message)."""
    if "news.google.com" in url:
        time.sleep(GOOGLE_PAUSE)
    body = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                body = resp.read()
            break
        except urllib.error.HTTPError as exc:
            # 429 = "too many requests": wait a bit and try again.
            if exc.code == 429 and attempt < 2:
                time.sleep(20 * (attempt + 1))
                continue
            return None, f"HTTPError: {exc}"[:200]
        except Exception as exc:  # network errors, timeouts...
            return None, f"{type(exc).__name__}: {exc}"[:200]
    parsed = feedparser.parse(body)
    if not parsed.entries:
        return None, "Downloaded, but it contained no stories (not a working RSS feed)"
    return parsed, None


def entry_time(entry):
    """When the story was published, as an aware datetime (or None)."""
    for key in ("published_parsed", "updated_parsed"):
        value = entry.get(key)
        if value:
            return datetime(*value[:6], tzinfo=timezone.utc)
    return None


def google_related(summary_html):
    """
    Google News 'topic' feeds list several outlets covering one story inside the
    description, like:  <li><a href="URL">Headline</a> <font>Outlet</font></li>
    Return them as (headline, url, outlet) tuples.
    """
    found = []
    for li in re.findall(r"<li>(.*?)</li>", summary_html or "", flags=re.S):
        link = re.search(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', li, flags=re.S)
        outlet = re.search(r"<font[^>]*>(.*?)</font>", li, flags=re.S)
        if link and outlet:
            found.append((strip_html(link.group(2)), html.unescape(link.group(1)), strip_html(outlet.group(1))))
    return found


def articles_from_feed(feed_cfg, parsed, section_id, rules):
    """Turn one parsed feed into a list of simple article dicts."""
    out = []
    is_google = "news.google.com" in feed_cfg["url"]
    for entry in parsed.entries:
        title = strip_html(entry.get("title", ""))
        link = entry.get("link", "")
        if not title or not link:
            continue
        published = entry_time(entry)
        outlet = feed_cfg["name"]
        source_url = ""
        description = ""

        if is_google:
            # Google News puts the real outlet in <source>, and adds " - Outlet" to titles.
            src = entry.get("source") or {}
            source_url = src.get("href", "")
            link_domain = domain_of(link)
            # Real outlet name if Google gave one; otherwise the article's web address.
            outlet = src.get("title") or (link_domain if link_domain != "news.google.com" else outlet)
            if title.endswith(" - " + outlet):
                title = title[: -len(" - " + outlet)]
            related = google_related(entry.get("summary", ""))
            group = make_id(link)  # everything listed together is one story
            if related:
                for r_title, r_url, r_outlet in related:
                    if rules.is_blocked(r_outlet, r_url) or mentions(r_title, rules.skip):
                        continue
                    out.append(dict(title=r_title, url=r_url, outlet=r_outlet, desc="", text="",
                                    time=published, section=section_id, group=group, relevant=None))
                continue
        else:
            description = first_sentence(entry.get("summary") or entry.get("description", ""))
            if description.lower().rstrip(".…") == title.lower().rstrip("."):
                description = ""

        if rules.is_blocked(outlet, link, source_url):
            continue
        if mentions(title, rules.skip):
            continue
        # Full text (when the feed includes it) is used to spot deadlines.
        content = entry.get("content") or []
        full = strip_html((content[0].get("value") if content else "") or entry.get("summary", ""))[:4000]
        out.append(dict(title=title, url=link, outlet=outlet, desc=description, text="" if is_google else full,
                        time=published, section=section_id, group=None,
                        # Feeds marked always_relevant count as on-topic for their section
                        # even if the headline doesn't name a place.
                        relevant=section_id if feed_cfg.get("always_relevant") else None))
    return out


def fetch_all(config, rules):
    """Download every News feed. Returns (articles, health_report)."""
    socket.setdefaulttimeout(FETCH_TIMEOUT)
    articles, health = [], []
    checked = now_eastern().isoformat(timespec="minutes")
    for section in config["news"]["sections"]:
        for feed_cfg in section["feeds"]:
            parsed, error = fetch_feed(feed_cfg["url"])
            items = articles_from_feed(feed_cfg, parsed, section["id"], rules) if parsed else []
            print(f"  [{'OK ' if parsed else 'FAIL'}] {section['id']:6} {feed_cfg['name']}: "
                  f"{len(items) if parsed else error}")
            health.append(dict(tab="News", section=section["title"], name=feed_cfg["name"],
                               url=feed_cfg["url"], ok=parsed is not None,
                               items=len(items), error=error, checked=checked))
            articles.extend(items)
    return articles, health


# ---------------------------------------------------------------------------
# Grouping articles into stories
# ---------------------------------------------------------------------------

def cluster(articles):
    """
    Put articles about the same story together.
    Two articles join the same story if Google listed them together, or if
    their headlines share most of their meaningful words.
    """
    stories = []          # each: {"articles": [...], "words": set()}
    by_group = {}
    seen_urls = set()
    for art in articles:
        if art["url"] in seen_urls:
            continue      # exact duplicate link
        seen_urls.add(art["url"])
        art_words = words(art["title"])
        target = by_group.get(art["group"]) if art["group"] else None
        if target is None:
            for story in stories:
                if same_story(art_words, story["words"]):
                    target = story
                    break
        if target is None:
            target = {"articles": [], "words": set(art_words)}
            stories.append(target)
        target["articles"].append(art)
        if art["group"]:
            by_group[art["group"]] = target
    return stories


def summarize_story(story, rules, max_age):
    """Turn a cluster of articles into one display item (or None if too old)."""
    arts = story["articles"]
    now = datetime.now(timezone.utc)
    times = [a["time"] for a in arts if a["time"]]
    newest = max(times) if times else None
    if newest and now - newest > max_age:
        return None

    # One link per outlet, most trusted first (wire services win).
    by_outlet = {}
    for a in sorted(arts, key=lambda a: -rules.trust_of(a["outlet"])):
        by_outlet.setdefault(a["outlet"].lower(), a)
    ranked = list(by_outlet.values())
    # Paywalled outlets still count toward "how many outlets covered this", but
    # we only link to ones you can read for free. No free link -> skip the story.
    free = [a for a in ranked if not rules.is_paywalled(a["outlet"], a["url"])]
    if not free:
        return None
    lead = free[0]
    desc = next((a["desc"] for a in free if a["desc"]), "")

    # Which section does the story belong in?  The one most of its articles came from.
    sections = [a["section"] for a in arts]
    section = max(set(sections), key=sections.count)

    outlets = len(ranked)
    trust = rules.trust_of(lead["outlet"])
    hours_old = (now - newest).total_seconds() / 3600 if newest else 24
    score = outlets * 2 + trust * 1.5 + max(0, 24 - hours_old) / 8

    return dict(
        id=make_id(lead["title"].lower()),
        title=lead["title"],
        desc=desc,
        time=newest.isoformat() if newest else None,
        section=section,
        sections=set(sections),
        relevant={a["relevant"] for a in arts if a["relevant"]},
        text=" ".join(a["title"] + " " + a["desc"] for a in arts),
        outlets=outlets,
        links=[dict(outlet=a["outlet"], url=a["url"]) for a in free[:3]],
        urls=[a["url"] for a in arts],
        words=story["words"],
        score=round(score, 2),
    )


# ---------------------------------------------------------------------------
# History: never show the same story twice
# ---------------------------------------------------------------------------

def load_history():
    hist = load_json(HISTORY_FILE, {})
    hist.setdefault("urls", {})     # url -> date shown
    hist.setdefault("titles", [])   # [date, headline] of recent stories
    return hist


def prune_history(hist, today):
    cutoff = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    hist["urls"] = {u: d for u, d in hist["urls"].items() if d >= cutoff}
    hist["titles"] = [t for t in hist["titles"] if t[0] >= cutoff]


def already_shown(item, hist, recent_days, today):
    if any(u in hist["urls"] for u in item["urls"]):
        return True
    cutoff = (today - timedelta(days=recent_days)).isoformat()
    return any(d >= cutoff and same_story(item["words"], words(t)) for d, t in hist["titles"])


def remember(item, hist, today):
    day = today.isoformat()
    for u in item["urls"]:
        hist["urls"][u] = day
    hist["titles"].append([day, item["title"]])


def public(item, new=False):
    """Only the fields the app needs."""
    out = {k: item[k] for k in ("id", "title", "desc", "time", "outlets", "links")}
    if new:
        out["new"] = True
        out["added"] = now_eastern().isoformat(timespec="minutes")
    return out


# ---------------------------------------------------------------------------
# The two modes
# ---------------------------------------------------------------------------

def build_morning(config, rules):
    today = now_eastern().date()
    news_cfg = config["news"]
    max_age = timedelta(hours=news_cfg.get("max_age_hours", 36))
    print("Fetching feeds for the morning edition…")
    articles, health = fetch_all(config, rules)
    stories = [s for s in (summarize_story(c, rules, max_age) for c in cluster(articles)) if s]

    hist = load_history()
    prune_history(hist, today)
    # If today's edition is being rebuilt (e.g. a manual run), forget today's picks first.
    hist["urls"] = {u: d for u, d in hist["urls"].items() if d != today.isoformat()}
    hist["titles"] = [t for t in hist["titles"] if t[0] != today.isoformat()]

    # Pick stories section by section. Local first, so a Paterson story
    # lands in Local rather than New Jersey; then display in the normal order.
    order = [s["id"] for s in news_cfg["sections"]]
    picked = {sid: [] for sid in order}
    used = []
    for sid in reversed(order):
        sec_cfg = next(s for s in news_cfg["sections"] if s["id"] == sid)
        must = sec_cfg.get("must_mention")
        if must:
            # e.g. Local: the story must name a Passaic County town (or come from a
            # feed marked always_relevant), no matter which feed found it.
            pool = [s for s in stories if sid in s["relevant"] or mentions(s["text"], must)]
        else:
            pool = [s for s in stories if s["section"] == sid]
        candidates = sorted(pool, key=lambda s: -s["score"])
        for item in candidates:
            if len(picked[sid]) >= sec_cfg["count"]:
                break
            if any(item is u or same_story(item["words"], u["words"]) for u in used):
                continue
            if already_shown(item, hist, recent_days=2, today=today):
                continue
            picked[sid].append(item)
            used.append(item)

    for item in used:
        remember(item, hist, today)

    edition = dict(
        edition=today.isoformat(),
        generated=now_eastern().isoformat(timespec="minutes"),
        updated=now_eastern().isoformat(timespec="minutes"),
        sections=[dict(id=s["id"], title=s["title"], items=[public(i) for i in picked[s["id"]]])
                  for s in news_cfg["sections"]],
    )
    save_json(NEWS_FILE, edition)
    save_json(HISTORY_FILE, hist)

    # The other tabs are built once a day, with the morning edition.
    # If one of them fails, the News tab is still published.
    import interesting
    try:
        interesting.build_interesting(config, rules, health)
    except Exception as exc:
        print(f"!! Interesting tab failed: {exc!r}")
    import know
    try:
        know.build_know(config, rules, health)
    except Exception as exc:
        print(f"!! Should Know tab failed: {exc!r}")
    import opps
    try:
        opps.build_opps(config, rules, health)
    except Exception as exc:
        print(f"!! Opportunities tab failed: {exc!r}")

    save_json(HEALTH_FILE, dict(checked=now_eastern().isoformat(timespec="minutes"), feeds=health))
    total = sum(len(v) for v in picked.values())
    print(f"Morning edition written: {total} stories " +
          ", ".join(f"{k}={len(v)}" for k, v in picked.items()))


def build_check(config, rules):
    """Daytime check: add only MAJOR new stories to today's edition."""
    today = now_eastern().date()
    edition = load_json(NEWS_FILE, None)
    if not edition or edition.get("edition") != today.isoformat():
        print("No edition for today yet — building the morning edition instead.")
        return build_morning(config, rules)

    news_cfg = config["news"]
    need = news_cfg.get("major_story_outlets", 5)
    limit = news_cfg.get("max_additions_per_check", 2)
    print(f"Daytime check: looking for stories covered by {need}+ outlets…")
    articles, _ = fetch_all(config, rules)
    stories = [s for s in (summarize_story(c, rules, timedelta(hours=12)) for c in cluster(articles)) if s]

    hist = load_history()
    existing = [words(i["title"]) for sec in edition["sections"] for i in sec["items"]]
    added = 0
    for item in sorted(stories, key=lambda s: -s["score"]):
        if added >= limit:
            break
        if item["outlets"] < need:
            continue
        if any(same_story(item["words"], w) for w in existing):
            continue
        if already_shown(item, hist, recent_days=1, today=today):
            continue
        section = next(s for s in edition["sections"] if s["id"] == item["section"])
        section["items"].insert(0, public(item, new=True))  # newest on top of its section
        existing.append(item["words"])
        remember(item, hist, today)
        added += 1
        print(f"  + [{item['section']}] {item['title']} ({item['outlets']} outlets)")

    if added:
        edition["updated"] = now_eastern().isoformat(timespec="minutes")
        save_json(NEWS_FILE, edition)
        save_json(HISTORY_FILE, hist)
    print(f"Daytime check done: {added} major stor{'y' if added == 1 else 'ies'} added.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["auto", "morning", "check"], default="auto")
    args = parser.parse_args()

    config = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8"))
    rules = Rules(config)
    now = now_eastern()
    mode = args.mode

    if mode == "auto":
        edition = load_json(NEWS_FILE, {})
        has_today = edition.get("edition") == now.date().isoformat()
        if not has_today and now.hour >= 6:
            mode = "morning"
        elif has_today and 8 <= now.hour <= 22 and now.hour % 2 == 0:
            mode = "check"
        else:
            print(f"Nothing to do at {now:%H:%M} Eastern.")
            return

    print(f"Mode: {mode}  ({now:%Y-%m-%d %H:%M} Eastern)")
    if mode == "morning":
        build_morning(config, rules)
    else:
        build_check(config, rules)


if __name__ == "__main__":
    sys.exit(main())
