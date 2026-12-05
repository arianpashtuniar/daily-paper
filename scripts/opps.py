"""
opps.py — builds the Opportunities tab.

Jobs, apprenticeships, free classes, events and (most important) NEW state and
county programs. Unlike the News tab, an opportunity stays listed for a while
(max_age_days in sources.yaml) so you don't miss it, and drops off once its
deadline has passed. Anything published in the last 7 days is "New this week".

Deadlines: read from the source's own text when it states one, e.g.
"applications are due Jan. 15" or "apply by March 1, 2027". If a source doesn't
say, no deadline is shown (we never guess).
"""

import re
from datetime import date, datetime, timedelta, timezone

import build

STATE_FILE = build.STATE_DIR / "opps.json"
OUT_FILE = build.DATA_DIR / "opps.json"

MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
          "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
MONTH_RE = r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
DEADLINE_RE = re.compile(
    r"(deadline(?: to apply| for applications)?(?: is| of)?|apply by|apply before|applications? (?:are |is |were |was )?(?:due|accepted (?:through|until)|open (?:through|until)|close[sd]?|must be (?:received|submitted) by)(?: on| by)?"
    r"|due (?:by|on)|register by|registration (?:closes|ends|deadline is)|submissions? (?:are )?due|no later than|until|through)"
    r"\s*(?:[A-Z][a-z]+day,?\s*)?" + MONTH_RE + r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?",
    re.I)


def find_deadline(text, published, today):
    """The first future deadline stated in the text, or None."""
    for m in DEADLINE_RE.finditer(text or ""):
        month = MONTHS[m.group(2)[:3].lower()]
        day = int(m.group(3))
        year = int(m.group(4)) if m.group(4) else (published or today).year
        try:
            d = date(year, month, day)
        except ValueError:
            continue
        if not m.group(4) and d < (published or today) - timedelta(days=60):
            d = date(year + 1, month, day)        # "Jan 15" written in December means next year
        if d >= today:
            return d
    return None


def build_opps(config, rules, health):
    cfg = config.get("opportunities")
    if not cfg:
        return
    today = build.now_eastern().date()
    checked = build.now_eastern().isoformat(timespec="minutes")
    print("Opportunities tab…")
    state = build.load_json(STATE_FILE, {})
    seen = state.setdefault("first_seen", {})        # item id -> first date we saw it

    used_words, picks, cands = [], {}, {}
    for sec in cfg["sections"]:
        max_age = timedelta(days=sec.get("max_age_days", 30))
        articles = []
        for f in sec["feeds"]:
            parsed, error = build.fetch_feed(f["url"])
            items = build.articles_from_feed(f, parsed, sec["id"], rules) if parsed else []
            health.append(dict(tab="Opportunities", section=sec["title"], name=f["name"], url=f["url"],
                               ok=parsed is not None, items=len(items), error=error, checked=checked))
            articles.extend(items)
        skip = cfg.get("skip_titles", [])
        articles = [a for a in articles if not any(w.lower() in a["title"].lower() for w in skip)]
        for key in ("must_mention", "must_mention_place"):        # a story must match both lists
            if sec.get(key):
                articles = [a for a in articles if build.mentions(a["title"] + " " + a["desc"], sec[key])]
        if sec.get("local_only"):
            outlets = [x.lower() for x in cfg.get("local_outlets", [])]
            articles = [a for a in articles
                        if any(x in a["outlet"].lower() for x in outlets)
                        or build.mentions(a["title"] + " " + a["desc"], ["NJ", "N.J.", "New Jersey", "Passaic County"])]

        candidates = []
        for c in build.cluster(articles):
            s = build.summarize_story(c, rules, max_age)
            if not s:
                continue
            published = datetime.fromisoformat(s["time"]).date() if s["time"] else None
            text = " ".join(a["title"] + ". " + a.get("text", "") + " " + a["desc"] for a in c["articles"])
            deadline = find_deadline(text, published, today)
            # A stated deadline that has already passed means the opportunity is over.
            if DEADLINE_RE.search(text) and deadline is None and published and (today - published).days > 3:
                continue
            seen.setdefault(s["id"], today.isoformat())
            new_week = (published or date.fromisoformat(seen[s["id"]])) >= today - timedelta(days=7)
            s.update(deadline=deadline, new_week=new_week)
            candidates.append(s)

        # Order: new this week first, then soonest deadline, then newest.
        candidates.sort(key=lambda s: (not s["new_week"], s["deadline"] or date.max,
                                       -(datetime.fromisoformat(s["time"]).timestamp() if s["time"] else 0)))
        cands[sec["id"]] = candidates

    # Pick the specific sections first (events, jobs, classes, apprenticeships), then
    # programs, so e.g. a free class lands in "Free classes" rather than "New programs".
    # They're still shown in the order of sources.yaml.
    for sec in reversed(cfg["sections"]):
        picked = []
        for s in cands[sec["id"]]:
            if len(picked) >= sec["count"]:
                break
            if any(build.same_story(s["words"], w) for w in used_words):
                continue                                # already in another section
            picked.append(s)
            used_words.append(s["words"])
        picks[sec["id"]] = picked
    sections_out = [dict(id=sec["id"], title=sec["title"], items=[
        {**build.public(s), "deadline": s["deadline"].isoformat() if s["deadline"] else None,
         "new_week": s["new_week"]} for s in picks[sec["id"]]]) for sec in cfg["sections"]]

    cutoff = (today - timedelta(days=90)).isoformat()
    state["first_seen"] = {k: v for k, v in seen.items() if v >= cutoff}
    build.save_json(OUT_FILE, dict(edition=today.isoformat(), generated=checked, sections=sections_out,
                                   quick_links=cfg.get("quick_links", [])))
    build.save_json(STATE_FILE, state)
    print("Opportunities written: " + ", ".join(f"{s['id']}={len(s['items'])}" for s in sections_out))
