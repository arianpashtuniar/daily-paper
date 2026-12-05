"""
interesting.py — builds the Interesting tab (videos + "how it works" articles).

Called by build.py during the morning edition. Writes site/data/interesting.json
and remembers everything in state/videos.json so nothing is ever shown twice.

Works in two levels:
  * WITHOUT a YouTube key (free, nothing to set up): uses each channel's public
    RSS feed, which only lists its ~15 newest uploads. Older videos build up
    over time as the robot keeps seeing them. No video lengths.
  * WITH a free YouTube Data API key (saved as the GitHub secret YOUTUBE_API_KEY):
    also pulls each channel's older videos (its back catalog) and every video's
    length, and reliably skips Shorts.
"""

import json
import os
import random
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import build  # shared helpers: fetch_feed, first_sentence, mentions, load_json...

STATE_FILE = build.STATE_DIR / "videos.json"
OUT_FILE = build.DATA_DIR / "interesting.json"
API = "https://www.googleapis.com/youtube/v3/"
BACKLOG_PER_CHANNEL = 500     # how many older videos to remember per channel (with a key)
RECENT_DAYS = 14              # "recent upload" means within this many days
SHORTS_MAX_SECONDS = 180      # anything this short is treated as a Short


# ---------------------------------------------------------------------------
# YouTube helpers
# ---------------------------------------------------------------------------

def http_get(url):
    req = urllib.request.Request(url, headers=build.HEADERS)
    with urllib.request.urlopen(req, timeout=build.FETCH_TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def resolve_handle(handle):
    """Find a channel's permanent ID from its @handle by reading its YouTube page."""
    page = http_get(f"https://www.youtube.com/@{handle}")
    for pattern in (r'"externalId":"(UC[\w-]{22})"',
                    r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
                    r'"channelId":"(UC[\w-]{22})"'):
        match = re.search(pattern, page)
        if match:
            return match.group(1)
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def is_short_no_key(video_id):
    """
    Without a key we can't see video length, but YouTube answers the address
    youtube.com/shorts/ID normally for a Short, and redirects it for a normal video.
    """
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        req = urllib.request.Request(f"https://www.youtube.com/shorts/{video_id}", headers=build.HEADERS, method="HEAD")
        with opener.open(req, timeout=10) as resp:
            return resp.status == 200
    except urllib.error.HTTPError as exc:
        return False if exc.code in (301, 302, 303, 307, 308) else None
    except Exception:
        return None  # unknown; we'll allow it


def api_get(endpoint, key, **params):
    params["key"] = key
    url = API + endpoint + "?" + urllib.parse.urlencode(params)
    return json.loads(http_get(url))


def iso_duration_to_seconds(text):
    """YouTube writes lengths like PT1H2M3S. Turn that into seconds."""
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", text or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


# ---------------------------------------------------------------------------
# Gathering videos
# ---------------------------------------------------------------------------

def gather_videos(cfg, state, health, key, checked):
    """Refresh the pool of known videos from every channel."""
    pool = state["videos"]
    today = build.now_eastern().date().isoformat()

    for ch in cfg["channels"]:
        name, handle = ch["name"], ch.get("handle", "")
        cache = state["channels"].setdefault(handle or name, {})
        note = ""

        # 1) Make sure we have the right channel ID (check the handle once a month).
        channel_id = cache.get("id") or ch.get("id") or ""
        if handle and cache.get("checked", "") < (build.now_eastern().date() - timedelta(days=30)).isoformat():
            try:
                found = resolve_handle(handle)
                if found:
                    if ch.get("id") and found != ch["id"]:
                        note = f"ID in sources.yaml was wrong; using {found} from @{handle}. "
                    channel_id = found
                    cache.update(id=found, checked=today)
            except Exception as exc:
                note = f"Couldn't look up @{handle} ({type(exc).__name__}). "
        if not channel_id:
            health.append(dict(tab="Interesting", section="YouTube", name=name, url=f"https://www.youtube.com/@{handle}",
                               ok=False, items=0, error=note + "No channel ID found.", checked=checked))
            continue

        # 2) The free RSS feed: newest ~15 uploads.
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
        parsed, error = build.fetch_feed(feed_url)
        count = 0
        if parsed:
            for e in parsed.entries:
                vid = e.get("yt_videoid")
                if not vid:
                    continue
                published = build.entry_time(e)
                v = pool.setdefault(vid, {})
                v.update(t=build.strip_html(e.get("title", "")), c=name,
                         p=published.isoformat() if published else v.get("p"),
                         x=build.first_sentence(e.get("summary", ""), 180))
                count += 1

        # 3) With a key: the back catalog (older videos), refreshed monthly.
        if key and cache.get("backfilled", "") < (build.now_eastern().date() - timedelta(days=30)).isoformat():
            try:
                uploads = "UU" + channel_id[2:]
                token, got = None, 0
                while got < BACKLOG_PER_CHANNEL:
                    params = dict(part="snippet", playlistId=uploads, maxResults=50)
                    if token:
                        params["pageToken"] = token
                    data = api_get("playlistItems", key, **params)
                    for it in data.get("items", []):
                        sn = it["snippet"]
                        vid = sn.get("resourceId", {}).get("videoId")
                        if not vid or sn.get("title") in ("Private video", "Deleted video"):
                            continue
                        v = pool.setdefault(vid, {})
                        v.setdefault("t", sn["title"])
                        v.setdefault("c", name)
                        v.setdefault("p", sn.get("publishedAt"))
                        v.setdefault("x", build.first_sentence(sn.get("description", ""), 180))
                        got += 1
                    token = data.get("nextPageToken")
                    if not token:
                        break
                cache["backfilled"] = today
                note += f"Loaded {got} older videos. "
            except Exception as exc:
                note += f"Back-catalog failed ({type(exc).__name__}: {str(exc)[:80]}). "

        health.append(dict(tab="Interesting", section="YouTube", name=name, url=feed_url,
                           ok=parsed is not None, items=count,
                           error=(note + (error or "")).strip() or None,
                           note=f"Channel ID {channel_id}", checked=checked))

    # 4) With a key: fetch lengths for any video we don't know yet (50 per request).
    if key:
        missing = [vid for vid, v in pool.items() if v.get("d") is None]
        for i in range(0, len(missing), 50):
            batch = missing[i:i + 50]
            try:
                data = api_get("videos", key, part="contentDetails", id=",".join(batch))
            except Exception as exc:
                print(f"  Couldn't fetch video lengths: {exc}")
                break
            for it in data.get("items", []):
                pool[it["id"]]["d"] = iso_duration_to_seconds(it["contentDetails"].get("duration"))
            for vid in batch:                        # deleted/private videos: mark unusable
                pool[vid].setdefault("d", 0)


def pick_videos(cfg, state, key, today):
    """Choose today's videos: some recent, some older, never repeats, few per channel."""
    pool, shown = state["videos"], state["shown"]
    wanted = cfg.get("videos_per_day", 12)
    per_channel = cfg.get("max_per_channel", 2)
    n_recent = round(wanted * cfg.get("newest_share", 0.5))
    skip_shorts = cfg.get("skip_shorts", True)
    allowed = {c["name"] for c in cfg["channels"]}  # removed channels stop appearing

    now = datetime.now(timezone.utc)
    def age_days(v):
        try:
            return (now - datetime.fromisoformat(v["p"].replace("Z", "+00:00"))).days
        except Exception:
            return 9999

    fresh = [(vid, v) for vid, v in pool.items()
             if vid not in shown and v.get("c") in allowed and v.get("t")]
    recent = sorted((x for x in fresh if age_days(x[1]) <= RECENT_DAYS), key=lambda x: x[1].get("p", ""), reverse=True)
    older = [x for x in fresh if age_days(x[1]) > RECENT_DAYS]
    random.Random(today).shuffle(older)  # same picks if today's edition is rebuilt

    picked, per = [], {}

    def ok(vid, v):
        if per.get(v["c"], 0) >= per_channel:
            return False
        if skip_shorts:
            if key and v.get("d") is not None:
                if v["d"] < SHORTS_MAX_SECONDS:  # includes 0 = deleted/private
                    return False
            elif v.get("s") is None:
                v["s"] = is_short_no_key(vid)
            if v.get("s"):
                return False
        return True

    for group, limit in ((recent, n_recent), (older, wanted), (recent, wanted)):
        for vid, v in group:
            if len(picked) >= limit:
                break
            if any(vid == p[0] for p in picked) or not ok(vid, v):
                continue
            picked.append((vid, v))
            per[v["c"]] = per.get(v["c"], 0) + 1
    return picked[:wanted]


def pick_articles(cfg, state, rules, health, checked):
    """Newest articles from the article feeds, taking turns between feeds."""
    shown = state["articles_shown"]
    per_feed = []
    for feed in cfg.get("article_feeds", []):
        parsed, error = build.fetch_feed(feed["url"])
        items = []
        if parsed:
            for e in parsed.entries:
                link, title = e.get("link", ""), build.strip_html(e.get("title", ""))
                published = build.entry_time(e)
                if not link or not title or link in shown:
                    continue
                if published and datetime.now(timezone.utc) - published > timedelta(days=10):
                    continue
                if rules.is_blocked(feed["name"], link) or rules.is_paywalled(feed["name"], link) \
                        or build.mentions(title, rules.skip):
                    continue
                items.append(dict(title=title, url=link, outlet=feed["name"], time=published,
                                  desc=build.first_sentence(e.get("summary") or e.get("description", ""))))
        health.append(dict(tab="Interesting", section="Articles", name=feed["name"], url=feed["url"],
                           ok=parsed is not None, items=len(items), error=error, checked=checked))
        per_feed.append(sorted(items, key=lambda a: a["time"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True))

    random.Random(build.now_eastern().date().isoformat()).shuffle(per_feed)
    picked, wanted = [], cfg.get("articles_per_day", 3)
    while len(picked) < wanted and any(per_feed):
        for items in per_feed:
            if items and len(picked) < wanted:
                picked.append(items.pop(0))
    return picked


# ---------------------------------------------------------------------------
# Main entry point (called from build.py's morning edition)
# ---------------------------------------------------------------------------

def build_interesting(config, rules, health):
    cfg = config.get("interesting")
    if not cfg:
        return
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    today = build.now_eastern().date().isoformat()
    checked = build.now_eastern().isoformat(timespec="minutes")
    print(f"Interesting tab ({'with' if key else 'without'} YouTube key)…")

    state = build.load_json(STATE_FILE, {})
    for k in ("videos", "shown", "articles_shown", "channels"):
        state.setdefault(k, {})
    # If today's edition is being rebuilt, forget today's picks first.
    state["shown"] = {k: d for k, d in state["shown"].items() if d != today}
    state["articles_shown"] = {k: d for k, d in state["articles_shown"].items() if d != today}

    gather_videos(cfg, state, health, key, checked)
    videos = pick_videos(cfg, state, key, today)
    articles = pick_articles(cfg, state, rules, health, checked)

    items = []
    for vid, v in videos:
        state["shown"][vid] = today
        items.append(dict(
            id=f"yt-{vid}", type="video", title=v["t"], desc=v.get("x", ""),
            time=v.get("p"), duration=v.get("d") or None,
            thumb=f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
            links=[dict(outlet=v["c"], url=f"https://www.youtube.com/watch?v={vid}")],
        ))
    # Slot an article in after every few videos.
    gap = max(2, len(items) // (len(articles) + 1)) if articles else 0
    for n, a in enumerate(articles):
        state["articles_shown"][a["url"]] = today
        items.insert(min(len(items), (n + 1) * gap + n), dict(
            id="a-" + build.make_id(a["url"]), type="article", title=a["title"], desc=a["desc"],
            time=a["time"].isoformat() if a["time"] else None,
            links=[dict(outlet=a["outlet"], url=a["url"])],
        ))

    # Forget "already shown" records after a year (videos) / 60 days (articles).
    year_ago = (build.now_eastern().date() - timedelta(days=365)).isoformat()
    state["shown"] = {k: d for k, d in state["shown"].items() if d >= year_ago}
    two_months = (build.now_eastern().date() - timedelta(days=60)).isoformat()
    state["articles_shown"] = {k: d for k, d in state["articles_shown"].items() if d >= two_months}

    build.save_json(OUT_FILE, dict(edition=today, generated=checked, has_key=bool(key), items=items))
    build.save_json(STATE_FILE, state)
    print(f"Interesting tab written: {len(videos)} videos, {len(articles)} articles "
          f"(pool: {len(state['videos'])} known videos)")
