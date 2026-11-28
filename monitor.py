"""
DOOMSDAY TICKET HUNTER v2.0 - Playwright Edition
Monitors BookMyShow, District, TicketNew, PVR INOX
Sends Telegram alert when Doomsday tickets open in Pondicherry
Cost: Rs.0 | Runs on GitHub Actions every 5 minutes
"""

import os
import json
import hashlib
import time
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

# File paths
CONFIG_FILE = Path("config.json")
STATE_FILE = Path("seen.json")

# Browser headers to look like a real user
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9,ta;q=0.8",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Referer": "https://www.google.com/",
}

TIMEOUT = 25
RETRIES = 2
JS_THRESHOLD = 3000  # pages shorter than this need a real browser


# =============================================================
# TELEGRAM FUNCTIONS
# =============================================================

def tg_send_raw(token, chat_id, text):
    url = "https://api.telegram.org/bot" + token + "/sendMessage"
    data = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    for attempt in range(3):
        try:
            r = requests.post(url, data=data, timeout=15)
            if r.status_code == 200:
                return True
            print("  [TG ERROR] " + str(r.status_code) + " " + r.text[:100])
        except Exception as e:
            print("  [TG attempt " + str(attempt + 1) + "] " + str(e))
        time.sleep(3)
    return False


def send_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("  [WARN] Telegram credentials not set in GitHub Secrets")
        return
    ok = tg_send_raw(token, chat_id, text)
    if not ok:
        raise RuntimeError("Telegram delivery failed after retries")


def send_heartbeat(state):
    """Send a status ping so your client knows the bot is alive."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return

    count = state.get("_scan_count", 0) + 1
    state["_scan_count"] = count

    # Send heartbeat on scan 1, 2, 3 (for testing) then every 30 scans
    if count <= 3 or count % 30 == 0:
        now = datetime.now().astimezone().strftime("%d-%m-%Y %I:%M %p")
        msg = (
            "DOOMSDAY TICKET HUNTER - ACTIVE\n\n"
            "Scan #" + str(count) + "\n"
            + now + " IST\n\n"
            "Watching Pondicherry for:\n"
            "Tamil + English tickets\n\n"
            "Platforms checked:\n"
            "BookMyShow, District, TicketNew, PVR INOX\n\n"
            "I will alert you the moment tickets open!"
        )
        tg_send_raw(token, chat_id, msg)
        print("  [HEARTBEAT] Sent scan #" + str(count))


# =============================================================
# STATE - saves which alerts were already sent
# =============================================================

def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state):
    STATE_FILE.write_text(
        json.dumps(state, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )


# =============================================================
# PAGE FETCHER
# =============================================================

def fetch_plain(url):
    """Fast HTTP fetch - works for plain HTML sites like TicketNew."""
    for attempt in range(1, RETRIES + 2):
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
            if r.status_code == 200:
                return r.text
            print("    [HTTP " + str(r.status_code) + "]")
        except requests.exceptions.Timeout:
            print("    [TIMEOUT] attempt " + str(attempt))
        except Exception as e:
            print("    [FETCH ERROR] " + str(e))
        time.sleep(4 * attempt)
    return None


def fetch_browser(url, wait_selector=None):
    """
    Real headless Chrome browser via Playwright.
    Required for BookMyShow, District, PVR INOX (all use JavaScript).
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("    [ERROR] Playwright not installed")
        return None

    html = None
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                ]
            )
            ctx = browser.new_context(
                user_agent=HEADERS["User-Agent"],
                locale="en-IN",
                viewport={"width": 1280, "height": 800},
                extra_http_headers={"Accept-Language": "en-IN,en;q=0.9"},
            )
            page = ctx.new_page()

            # Block images and fonts to load faster
            page.route(
                re.compile(r"\.(png|jpg|jpeg|gif|webp|svg|woff2?|ttf|otf)$"),
                lambda route: route.abort()
            )

            page.goto(url, wait_until="domcontentloaded", timeout=30000)

            if wait_selector:
                try:
                    page.wait_for_selector(wait_selector, timeout=10000)
                except Exception:
                    pass  # continue even if selector not found

            page.wait_for_timeout(4000)  # let JavaScript finish
            html = page.content()
            browser.close()
    except Exception as e:
        print("    [BROWSER ERROR] " + str(e))
    return html


def smart_fetch(url, force_browser=False, wait_selector=None):
    """
    Try plain HTTP first. If page looks empty (JavaScript site),
    automatically switch to real browser mode.
    """
    if not force_browser:
        html = fetch_plain(url)
        if html and len(html) > JS_THRESHOLD:
            return html
        print("    [AUTO] Page too short - switching to browser mode")

    return fetch_browser(url, wait_selector=wait_selector)


# =============================================================
# DETECTION ENGINE - reads the page and finds ticket availability
# =============================================================

BOOKING_SIGNALS = [
    "book now",
    "book tickets",
    "buy tickets",
    "buy now",
    "get tickets",
    "select seats",
    "showtimes",
    "show timings",
    "tickets available",
    "book",
]

NEGATIVE_SIGNALS = [
    "coming soon",
    "not yet released",
    "currently unavailable",
    "no shows available",
    "no screenings",
    "notify me when available",
    "pre-register",
]

MONTH_PATTERN = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b", re.IGNORECASE
)


def get_page_text(html):
    """Strip HTML tags and return clean lowercase text."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "meta", "head", "svg"]):
        tag.decompose()
    return soup.get_text(separator=" ", strip=True).lower()


def is_ticket_available(html, movie_keyword, language, platform):
    """
    Returns True if the page shows this movie is bookable.
    Checks: movie name + language + booking button + no negative signals.
    """
    text = get_page_text(html)
    movie = movie_keyword.lower()
    lang = language.lower()

    # Check 1: Movie name must appear on page
    if movie not in text:
        print("    x Movie name not found on page")
        return False

    # Check 2: Language must appear on page
    if lang not in text and lang[:3] not in text:
        print("    x Language '" + language + "' not found on page")
        return False

    # Check 3: A booking button/signal must exist
    has_booking = any(signal in text for signal in BOOKING_SIGNALS)
    if not has_booking:
        print("    x No booking button found on page")
        return False

    # Check 4: Reject pages that say not available yet
    for neg in NEGATIVE_SIGNALS:
        if neg in text:
            print("    x Page says: '" + neg + "' - not available yet")
            return False

    # BookMyShow extra check: needs a date (month name) to be real listing
    if "bookmyshow" in platform.lower():
        if not MONTH_PATTERN.search(text):
            print("    x [BMS] No show date found - tickets not live yet")
            return False
        if "pondicherry" not in text and "puducherry" not in text:
            print("    x [BMS] Pondicherry not confirmed on page")
            return False

    # District extra check: needs actual book button
    if "district" in platform.lower():
        if "book tickets" not in text and "book now" not in text:
            print("    x [District] No book button found - not live yet")
            return False

    return True


def get_booking_link(html, platform_url, movie_keyword):
    """Try to find a direct booking link. Fall back to platform URL."""
    soup = BeautifulSoup(html, "lxml")
    movie = movie_keyword.lower()
    parsed = urlparse(platform_url)
    base = parsed.scheme + "://" + parsed.netloc

    booking_keywords = ["book", "ticket", "show", "seat", "buyticket"]
    link_keywords = ["book", "ticket", "buy", "show"]

    candidates = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        label = (a.get_text() + " " + str(a.get("class", ""))).lower()
        href_lower = href.lower()

        if any(kw in href_lower for kw in booking_keywords):
            if movie in href_lower or any(kw in label for kw in link_keywords):
                if href.startswith("http"):
                    candidates.append(href)
                elif href.startswith("/"):
                    candidates.append(base + href)

    # Remove duplicates, prefer shorter (more direct) URLs
    seen = set()
    unique = []
    for link in candidates:
        if link not in seen:
            seen.add(link)
            unique.append(link)

    unique.sort(key=len)
    return unique[0] if unique else platform_url


# =============================================================
# ALERT MESSAGE
# =============================================================

def build_alert(platform, language, booking_url):
    now = datetime.now().astimezone().strftime("%d-%m-%Y %I:%M %p")
    return (
        "DOOMSDAY TICKET ALERT!\n\n"
        "Movie: Doomsday\n"
        "Language: " + language + "\n"
        "City: Pondicherry / Puducherry\n"
        "Platform: " + platform + "\n\n"
        "BOOKING IS OPEN RIGHT NOW!\n\n"
        "TAP HERE TO BOOK YOUR SEATS:\n"
        + booking_url + "\n\n"
        "Detected at: " + now + " IST\n\n"
        "Seats fill in minutes - open the link immediately!"
    )


# =============================================================
# MAIN - runs every 5 minutes via GitHub Actions
# =============================================================

def main():
    print("=" * 60)
    print("  DOOMSDAY TICKET HUNTER v2.0")
    print("  " + datetime.now().astimezone().strftime("%d-%m-%Y %I:%M %p") + " IST")
    print("=" * 60)

    if not CONFIG_FILE.exists():
        print("[ERROR] config.json not found")
        sys.exit(1)

    config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    targets = config.get("targets", [])

    if not targets:
        print("[ERROR] No targets in config.json")
        sys.exit(1)

    state = load_state()
    send_heartbeat(state)  # ping Telegram so you know it's running
    alerts_sent = 0

    for target in targets:
        platform = target.get("platform", "Unknown")
        url = target.get("url", "").strip()
        movie = target.get("movie", "doomsday")
        languages = target.get("languages", ["Tamil", "English"])
        use_browser = target.get("use_browser", False)
        wait_selector = target.get("wait_selector", None)

        if not url or url.startswith("PASTE_"):
            print("\n[SKIP] " + platform + " - URL not configured")
            continue

        print("\n" + "-" * 60)
        print("  Platform: " + platform)
        print("  URL: " + url)
        print("  Mode: " + ("Browser" if use_browser else "Auto"))

        html = smart_fetch(url, force_browser=use_browser, wait_selector=wait_selector)

        if not html:
            print("  [FAIL] Could not load page - will retry next run")
            continue

        print("  Page size: " + str(len(html)) + " chars")

        for language in languages:
            print("\n  Checking " + language + "...")

            found = is_ticket_available(html, movie, language, platform)
            print("  Result: " + ("TICKETS AVAILABLE!" if found else "Not available yet"))

            if not found:
                continue

            # Create unique ID for this alert to avoid sending it twice
            alert_id = hashlib.sha256(
                (platform + "|" + url + "|" + language).encode()
            ).hexdigest()

            if state.get(alert_id):
                print("  [SKIP] Already sent this alert before")
                continue

            booking_url = get_booking_link(html, url, movie)
            message = build_alert(platform, language, booking_url)

            try:
                send_telegram(message)
                state[alert_id] = {
                    "sent_at": datetime.now().astimezone().isoformat(),
                    "platform": platform,
                    "language": language,
                    "url": booking_url,
                }
                save_state(state)
                alerts_sent += 1
                print("  ALERT SENT - " + language + " on " + platform)
            except Exception as e:
                print("  [TELEGRAM ERROR] " + str(e))

        time.sleep(2)  # small delay between platforms

    print("\n" + "=" * 60)
    print("  SCAN COMPLETE - Alerts sent: " + str(alerts_sent))
    save_state(state)
    print("=" * 60)


if __name__ == "__main__":
    main()
