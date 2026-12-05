"""One-off: which official public pages/feeds for the Opportunities tab answer from GitHub? Not used by the app."""
import time, urllib.request, urllib.parse, re
H = {"User-Agent": "PersonalDailyPaper/1.0 (personal RSS/data reader)", "Accept": "*/*"}
def t(label, url):
    s = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=30) as r:
            body = r.read().decode("utf-8", "replace"); ct = r.headers.get("Content-Type", "")
        items = len(re.findall(r"<item[ >]|<entry[ >]|BEGIN:VEVENT", body))
        title = re.search(r"<title[^>]*>(.*?)</title>", body, re.S)
        print(f"OK   {label} [{ct[:28]}, {len(body)}B, items={items}] {(title.group(1).strip()[:60] if title else '')!r} <- {url}")
    except Exception as e:
        print(f"FAIL {label} {type(e).__name__}: {str(e)[:90]} <- {url}")
G = lambda q, days: "https://news.google.com/rss/search?q=" + urllib.parse.quote_plus(q + f" when:{days}d") + "&hl=en-US&gl=US&ceid=US:en"
for label, url in [
  ("PCCC feed", "https://www.pccc.edu/feed/"),
  ("PCCC events feed", "https://www.pccc.edu/events/feed/"),
  ("Passaic County news (CivicPlus)", "https://www.passaiccountynj.org/RSSFeed.aspx?ModID=1&CID=All-newsflash.xml"),
  ("Passaic County calendar (CivicPlus)", "https://www.passaiccountynj.org/RSSFeed.aspx?ModID=58&CID=All-calendar.xml"),
  ("Passaic County home", "https://www.passaiccountynj.org/"),
  ("Wayne library feed", "https://www.waynepubliclibrary.org/feed/"),
  ("Wayne library events feed", "https://www.waynepubliclibrary.org/events/feed/"),
  ("Little Falls library feed", "https://www.littlefallslibrary.org/feed/"),
  ("Clifton library feed", "https://www.cliftonpl.org/feed/"),
  ("Paterson library feed", "https://www.patersonpl.org/feed/"),
  ("Woodland Park library feed", "https://www.woodlandparklibrary.org/feed/"),
  ("Totowa library feed", "https://www.totowalibrary.org/feed/"),
  ("NJEDA feed", "https://www.njeda.gov/feed/"),
  ("NJ Governor news page", "https://www.nj.gov/governor/news/news/"),
  ("NJ Labor press page", "https://www.nj.gov/labor/lwdhome/press/"),
  ("NJ apprenticeship page", "https://www.nj.gov/labor/careerservices/apprenticeship/"),
  ("NJ Career Network", "https://www.nj.gov/labor/career-services/"),
  ("NJ Civil Service jobs feed", "https://info.csc.nj.gov/jobannouncements/rss"),
  ("G: nj.gov new programs", G('site:nj.gov (program OR grant OR "applications" OR "now accepting" OR launches OR enroll OR scholarship OR apprenticeship OR training)', 14)),
  ("G: NJ Labor", G("site:nj.gov/labor", 30)),
  ("G: NJEDA", G("site:njeda.gov OR NJEDA", 14)),
  ("G: Passaic County gov", G("site:passaiccountynj.org", 30)),
  ("G: PCCC", G('"Passaic County Community College" OR site:pccc.edu', 21)),
  ("G: NJ apprenticeship", G('"New Jersey" apprenticeship (program OR applications OR registered)', 21)),
  ("G: free classes local", G('(free workshop OR free class OR free training OR job fair OR career fair) ("Passaic County" OR Paterson OR Wayne OR Clifton OR "Little Falls" OR "Woodland Park" OR Totowa)', 21)),
  ("G: local events", G('("Woodland Park" OR "Little Falls" OR Totowa OR Wayne OR Clifton OR Paterson) NJ (event OR festival OR "this weekend" OR library)', 7)),
  ("G: NJ youth/young adult programs", G('"New Jersey" ("young adults" OR "high school graduates" OR students OR "18 to 24") (program OR paid OR stipend OR applications OR deadline)', 14)),
]:
    t(label, url)
