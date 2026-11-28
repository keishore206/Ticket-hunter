"""
╔══════════════════════════════════════════════════════════════════╗
║   DOOMSDAY TICKET HUNTER  v2.0  —  Playwright Edition           ║
║   Real browser · JS rendering · 4 platforms · Telegram alerts   ║
║   Cost: ₹0  |  Runs: GitHub Actions every 5 min                 ║
╚══════════════════════════════════════════════════════════════════╝
"""

import os, json, hashlib, time, re, sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, urlencode, quote

import requests
from bs4 import BeautifulSoup

# ───────────────────────── PATHS ──────────────────────────────
CONFIG_FILE = Path("config.json")
STATE_FILE  = Path("seen.json")

# ─────────────────────── HTTP HEADERS ─────────────────────────
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9,ta;q=0.8",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Referer": "https://www.google.com/",
}
TIMEOUT  = 25
RETRIES  = 2
# Pages shorter than this char count are almost certainly JS-blank
JS_THRESHOLD = 3000


# ════════════════════════════════════════════════════════════════
#  TELEGRAM
# ════════════════════════════════════════════════════════════════
def _tg_post(token: str, chat_id: str, text: str) -> bool:
    url  = f"https://api.telegram.org/bot{token}/sendMessage"
    data = {
        "chat_id":                  chat_id,
        "text":                     text,
        "parse_mode":               "HTML",
        "disable_web_page_preview": False,
    }
    for attempt in range(1, RETRIES + 2):
        try:
            r = requests.post(url, data=data, timeout=15)
            if r.status_code == 200:
                return True
            print(f"  [TG {r.status_code}] {r.text[:120]}")
        except Exception as e:
            print(f"  [TG attempt {attempt}] {e}")
        time.sleep(3)
    return False


def send_telegram(text: str) -> None:
    token   = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("  [WARN] Telegram env vars missing.")
        return
    ok = _tg_post(token, chat_id, text)
    if not ok:
        raise RuntimeError("Telegram delivery failed.")


def heartbeat(state: dict) -> None:
    """Ping every ~30 cycles (~2.5 h) so client knows bot is alive."""
    token   = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return
    n = state.get("_hb", 0) + 1
    state["_hb"] = n
    if n % 30 != 1:
        return
    now = datetime.now().astimezone().strftime("%d-%m-%Y %I:%M %p")
    _tg_post(token, chat_id,
        f"🤖 <b>Doomsday Hunter</b> is active\n"
        f"🕐 {now} IST  |  Scan #{n}\n"
        f"📍 Watching Pondicherry  —  Tamil &amp; English")


# ════════════════════════════════════════════════════════════════
#  STATE
# ════════════════════════════════════════════════════════════════
def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
    )


# ════════════════════════════════════════════════════════════════
#  FETCHER — requests (fast) + Playwright fallback (JS pages)
# ════════════════════════════════════════════════════════════════
def fetch_plain(url: str) -> str | None:
    """HTTP GET — works for plain-HTML sites (TicketNew, District)."""
    for attempt in range(1, RETRIES + 2):
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
            if r.status_code == 200:
                return r.text
            print(f"    [HTTP {r.status_code}]")
        except requests.exceptions.Timeout:
            print(f"    [TIMEOUT] attempt {attempt}")
        except Exception as e:
            print(f"    [ERR] {e}")
        time.sleep(4 * attempt)
    return None


def fetch_browser(url: str, wait_selector: str | None = None) -> str | None:
    """
    Headless Chromium via Playwright.
    Used for JS-heavy sites: BookMyShow, PVR INOX, District App.
    """
    try:
        from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    except ImportError:
        print("    [PLAYWRIGHT] Not installed — pip install playwright")
        return None

    html = None
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage",
                      "--disable-blink-features=AutomationControlled"]
            )
            ctx  = browser.new_context(
                user_agent=HEADERS["User-Agent"],
                locale="en-IN",
                viewport={"width": 1280, "height": 800},
                extra_http_headers={"Accept-Language": "en-IN,en;q=0.9"},
            )
            page = ctx.new_page()

            # block images/fonts/ads — faster load
            page.route(re.compile(r"\.(png|jpg|jpeg|gif|webp|svg|woff2?|ttf|otf)$"),
                       lambda r: r.abort())

            page.goto(url, wait_until="domcontentloaded", timeout=30000)

            # wait for a key element if told
            if wait_selector:
                try:
                    page.wait_for_selector(wait_selector, timeout=12000)
                except PWTimeout:
                    pass  # continue anyway — maybe content already loaded

            # let JS settle
            page.wait_for_timeout(4000)
            html = page.content()
            browser.close()
    except Exception as e:
        print(f"    [PLAYWRIGHT ERROR] {e}")
    return html


def smart_fetch(url: str, force_browser: bool = False,
                wait_selector: str | None = None) -> str | None:
    """
    Try plain HTTP first. If the result looks like a JS shell
    (too short or missing key keywords), fall back to Playwright.
    """
    if not force_browser:
        html = fetch_plain(url)
        if html and len(html) > JS_THRESHOLD:
            return html
        print("    [AUTO] Plain HTML too short — switching to browser mode")

    return fetch_browser(url, wait_selector=wait_selector)


# ════════════════════════════════════════════════════════════════
#  DETECTION ENGINE
# ════════════════════════════════════════════════════════════════
BOOKING_SIGNALS = [
    "book now", "book tickets", "buy tickets", "buy now",
    "get tickets", "select seats", "book", "tickets available",
    "add to cart", "proceed", "showtimes", "show timings",
]
NEGATIVE_SIGNALS = [
    "coming soon", "not yet released", "currently unavailable",
    "no shows available", "no screenings", "notify me when available",
    "pre-register", "register your interest",
]
MONTH_RE = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b", re.I
)

# ── Platform-specific booking link patterns ────────────────────
PLATFORM_LINK_PATTERNS = {
    "bookmyshow": ["/buytickets/", "/movies/", "/book"],
    "district":   ["/movies/", "/book", "/show"],
    "ticketnew":  ["/movie-ticket/", "/booking/"],
    "pvr":        ["/movies/", "/buyticket"],
    "inox":       ["/movies/", "/buyticket"],
}


def _platform_key(platform: str) -> str:
    p = platform.lower()
    for key in PLATFORM_LINK_PATTERNS:
        if key in p:
            return key
    return ""


def _text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "meta", "head", "svg"]):
        t.decompose()
    return soup.get_text(separator=" ", strip=True).lower()


def detect(html: str, movie_kw: str, language: str, platform: str) -> bool:
    text = _text(html)
    kw   = movie_kw.lower()
    lang = language.lower()

    steps = [
        (kw in text,
         f"movie keyword '{movie_kw}'"),
        (lang in text or lang[:3] in text,
         f"language '{language}'"),
        (any(s in text for s in BOOKING_SIGNALS),
         "booking signal"),
    ]
    for ok, label in steps:
        if not ok:
            print(f"    ✗ {label} not found")
            return False

    for neg in NEGATIVE_SIGNALS:
        if neg in text:
            print(f"    ✗ Negative signal: '{neg}'")
            return False

    # ── BookMyShow specific ────────────────────────────────────
    if "bookmyshow" in platform.lower():
        # BMS shows dates on live movie cards — if no month name, not live
        if not MONTH_RE.search(text):
            print("    ✗ [BMS] No show date found — not live yet")
            return False
        # BMS URL must contain the city
        if "pondicherry" not in text and "puducherry" not in text:
            print("    ✗ [BMS] City not confirmed on page")
            return False

    # ── District specific ─────────────────────────────────────
    if "district" in platform.lower():
        # District shows "Book Tickets" button text when live
        if "book tickets" not in text and "book now" not in text:
            print("    ✗ [District] No 'Book Tickets' button detected")
            return False

    return True


def best_booking_link(html: str, platform_url: str, movie_kw: str, platform: str = "") -> str:
    """Extract the most direct booking link, falling back to platform URL."""
    soup  = BeautifulSoup(html, "lxml")
    kw    = movie_kw.lower()
    base  = f"{urlparse(platform_url).scheme}://{urlparse(platform_url).netloc}"
    pkey  = _platform_key(platform)
    patterns = PLATFORM_LINK_PATTERNS.get(pkey, ["book", "ticket", "show", "seat"])

    candidates = []
    for a in soup.find_all("a", href=True):
        href  = a["href"].strip()
        label = (a.get_text() + " " + str(a.get("class", ""))).lower()
        href_l = href.lower()
        if any(x in href_l for x in patterns):
            if kw in href_l or any(x in label for x in ["book", "ticket", "buy", "show"]):
                full = href if href.startswith("http") else base + href
                candidates.append(full)

    # de-dup, prefer shorter (more direct) URLs
    seen, unique = set(), []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            unique.append(c)
    unique.sort(key=len)
    return unique[0] if unique else platform_url


# ════════════════════════════════════════════════════════════════
#  ALERT MESSAGE
# ════════════════════════════════════════════════════════════════
def build_message(platform: str, language: str, booking_url: str) -> str:
    now = datetime.now().astimezone().strftime("%d-%m-%Y %I:%M %p")
    return (
        f"🚨🚨 <b>DOOMSDAY TICKET ALERT!</b> 🚨🚨\n\n"
        f"🎬 <b>Movie :</b> Doomsday\n"
        f"🌐 <b>Language :</b> {language}\n"
        f"📍 <b>City :</b> Pondicherry / Puducherry\n"
        f"🎟 <b>Platform :</b> {platform}\n\n"
        f"⚡ <b>BOOKING IS OPEN RIGHT NOW!</b>\n\n"
        f"👇 <b>TAP TO BOOK YOUR SEATS:</b>\n"
        f'🔗 <a href="{booking_url}">{booking_url}</a>\n\n'
        f"⏰ Detected at: <b>{now} IST</b>\n\n"
        f"⚠️ <i>Seats fill in minutes — open the link immediately!</i>"
    )


# ════════════════════════════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════════════════════════════
def main() -> None:
    print("=" * 62)
    print("  🎬  DOOMSDAY TICKET HUNTER  v2.0  —  Playwright Edition")
    print(f"  {datetime.now().astimezone().strftime('%d-%m-%Y %I:%M %p')} IST")
    print("=" * 62)

    if not CONFIG_FILE.exists():
        print("[ERROR] config.json not found.")
        sys.exit(1)

    config  = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    targets = config.get("targets", [])
    state   = load_state()
    heartbeat(state)

    alerts_sent = 0

    for target in targets:
        platform     = target.get("platform", "Unknown")
        url          = target.get("url", "").strip()
        movie        = target.get("movie", "doomsday")
        languages    = target.get("languages", ["Tamil", "English"])
        use_browser  = target.get("use_browser", False)
        wait_sel     = target.get("wait_selector", None)

        if not url or url.startswith("PASTE_"):
            print(f"\n[SKIP] {platform} — URL not set in config.json")
            continue

        print(f"\n{'─'*62}")
        print(f"  Platform : {platform}")
        print(f"  URL      : {url}")
        print(f"  Mode     : {'Browser (Playwright)' if use_browser else 'Auto (HTTP → Browser)'}")

        html = smart_fetch(url, force_browser=use_browser, wait_selector=wait_sel)
        if not html:
            print(f"  [FAIL] Could not load page — will retry next cycle.")
            continue

        print(f"  Page size: {len(html):,} chars")

        for language in languages:
            print(f"\n  Checking {language}…")
            found = detect(html, movie, language, platform)
            print(f"  Result   : {'✅ BOOKING OPEN' if found else '❌ Not available yet'}")

            if not found:
                continue

            # dedup key
            alert_id = hashlib.sha256(
                f"{platform}|{url}|{language}".encode()
            ).hexdigest()

            if state.get(alert_id):
                print(f"  [SKIP] Already alerted for this.")
                continue

            booking_url = best_booking_link(html, url, movie, platform)
            message     = build_message(platform, language, booking_url)

            try:
                send_telegram(message)
                state[alert_id] = {
                    "sent_at":  datetime.now().astimezone().isoformat(),
                    "platform": platform,
                    "language": language,
                    "url":      booking_url,
                }
                save_state(state)
                alerts_sent += 1
                print(f"  ✅ ALERT SENT — {language} on {platform}")
            except Exception as e:
                print(f"  [TG ERROR] {e}")

        time.sleep(3)   # polite gap between platforms

    print(f"\n{'='*62}")
    print(f"  CYCLE DONE  |  Alerts sent this run: {alerts_sent}")
    save_state(state)
    print("=" * 62)


if __name__ == "__main__":
    main()
