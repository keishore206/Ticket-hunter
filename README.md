# Doomsday Ticket Hunter

Automated Python agent that monitors movie ticket platforms every 5 minutes
for **Doomsday** in **Pondicherry** (Tamil + English) and sends a Telegram alert
the moment booking opens — even when your laptop is off.

## Quick Setup

1. **Clone / upload** this repo to GitHub (can be private)
2. Add two GitHub Secrets under `Settings → Secrets → Actions`:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. Enable **Read and write permissions** under `Settings → Actions → General → Workflow permissions`
4. Update `config.json` with the correct platform URLs for Pondicherry
5. Go to `Actions → Doomsday Ticket Hunter → Run workflow` to test

## Files

| File | Purpose |
|------|---------|
| `monitor.py` | Main monitoring agent |
| `config.json` | Platform URLs & settings |
| `requirements.txt` | Python packages |
| `seen.json` | Tracks already-sent alerts (auto-updated by GitHub Actions) |
| `.github/workflows/monitor.yml` | Scheduled runner (every 5 min) |

## How detection works

1. Fetches each platform's Pondicherry movie listing page
2. Strips JavaScript/noise, reads plain text
3. Checks for: movie name + language + booking signals
4. Rejects pages with "coming soon", "no shows", etc.
5. Deduplicates using SHA-256 hash — sends ONE alert per platform+language
6. Saves state to `seen.json` committed back to the repo

## Update config.json URLs

Replace each URL in `config.json` with the actual Pondicherry search result URL
from each platform. Example:
- BookMyShow: search "Doomsday" → select Pondicherry → copy the URL
- TicketNew: same approach
- District: same approach
- PVR INOX: same approach

---
*Built with Python · GitHub Actions · Telegram Bot API*
