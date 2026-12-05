# The Daily — my personal newspaper

A finite daily newspaper that replaces endless scrolling.
It's a website (installable on iPhone and Chromebook) hosted free on GitHub Pages.
A free GitHub "robot" (GitHub Actions) collects the news on a schedule.

## What's where
| File | What it is |
|---|---|
| `sources.yaml` | **The one file you edit**: every feed, the blocklist, how many stories per section |
| `scripts/build.py` | Fetches the feeds and builds each edition |
| `.github/workflows/update.yml` | The schedule: 6 AM edition + checks every 2 hours, 8 AM–10 PM Eastern |
| `site/` | The app itself (what you see on your phone) |
| `site/data/` | Today's edition, written by the robot. Don't edit by hand |
| `state/history.json` | Everything already shown, so nothing repeats |
| `site/sky-kart/index.html` | *Cumulus Cup*, a separate sky kart-racing game (one self-contained file, Three.js from a CDN). Served at `/sky-kart/` on the Pages site |

## Common tasks
- **Add or remove a feed / block an outlet:** open `sources.yaml` on GitHub → pencil icon ✏️ → edit → **Commit changes**.
- **Get a fresh edition right now:** **Actions** tab → **Update newspaper** → **Run workflow** → **Run workflow**.
- **See which feeds work:** in the app, scroll to the bottom of News → *Sources & which feeds are working*.

## Privacy
What you read, save and thumbs-up is stored only in the browser on each device. It is never uploaded.
The news pages themselves are public (anyone with the link could see the headlines).
