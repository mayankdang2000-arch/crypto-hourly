import json, os, sys, time, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

ENDPOINTS = [
    "https://api.binance.com",
    "https://data-api.binance.vision",
    "https://api.binance.us",
]
SYMBOLS = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "ZECUSDT", "HYPEUSDT", "TRXUSDT", "BNBUSDT", "WBTCUSDT", "PAXGUSDT", "ADAUSDT", "SUIUSDT", "AVAXUSDT", "NEARUSDT", "UNIUSDT", "DOGEUSDT", "LTCUSDT", "PEPEUSDT", "LINKUSDT", "DOTUSDT", "BCHUSDT", "HBARUSDT", "XLMUSDT", "AAVEUSDT", "ICPUSDT", "SHIBUSDT", "INJUSDT", "NEXOUSDT", "WLDUSDT", "FETUSDT", "FILUSDT", "STXUSDT"]

SLOW = 800
TOTAL = 5000            # closed hourly candles fetched per coin
MIN_CANDLES = 3000      # fewer than this: the EMA 800 is not reliable, coin is left out
TOP_N = 5
IST = timezone(timedelta(hours=5, minutes=30))

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")


def get_json(path):
    for base in list(ENDPOINTS):
        for attempt in range(3):
            try:
                with urllib.request.urlopen(base + path, timeout=20) as r:
                    data = json.load(r)
                ENDPOINTS.remove(base)
                ENDPOINTS.insert(0, base)      # remember the endpoint that works
                return data
            except urllib.error.HTTPError as e:
                if e.code in (429, 418, 503):
                    time.sleep(5 * (attempt + 1))
                    continue
                break                           # 451, 400...: try the next endpoint
            except Exception:
                time.sleep(2)
    return None


def fetch_recent(sym, total, now_ms):
    """The latest `total` closed hourly candles, fetched backwards in pages of 1000."""
    out, end = [], None
    while len(out) < total + 1:
        path = f"/api/v3/klines?symbol={sym}&interval=1h&limit=1000"
        if end is not None:
            path += f"&endTime={end}"
        batch = get_json(path)
        if not batch:
            break
        out = batch + out
        end = batch[0][0] - 1
        if len(batch) < 1000:
            break
        time.sleep(0.1)
    out = [c for c in out if c[6] < now_ms]     # closed candles only
    return out[-total:]


def ema_last(vals, n):
    a = 2 / (n + 1)
    e = vals[0]                                  # starts from the first close, like TradingView
    for v in vals[1:]:
        e = a * v + (1 - a) * e
    return e


def fmt(x):
    if x < 0.01:
        return f"{x:.8f}"
    if x < 100:
        return f"{x:.4f}"
    return f"{x:.2f}"


def send_telegram(text):
    if not TOKEN or not CHAT_ID:
        print("Telegram skipped: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is missing")
        return False
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
    try:
        with urllib.request.urlopen(url, data=data, timeout=20) as r:
            print("Telegram status:", r.status)
        return True
    except urllib.error.HTTPError as e:
        print("Telegram error: HTTP", e.code)      # the address contains the token, so it is not printed
    except Exception as e:
        print("Telegram error:", type(e).__name__)
    return False


now_ms = int(time.time() * 1000)

first = get_json("/api/v3/ticker/price")
if not first:
    print("Could not reach Binance")
    sys.exit(1)
exists = {d["symbol"] for d in first}

closes_by_sym, skipped, failed = {}, [], []
for sym in SYMBOLS:
    if sym not in exists:
        skipped.append(f"{sym}: not found on Binance")
        continue
    candles = fetch_recent(sym, TOTAL, now_ms)
    if not candles:
        failed.append(sym)
        continue
    if len(candles) < MIN_CANDLES:
        skipped.append(f"{sym}: NOT ENOUGH HISTORY ({len(candles)} hourly candles, needs {MIN_CANDLES})")
        continue
    closes_by_sym[sym] = [float(x[4]) for x in candles]

# latest prices are fetched after the candles, so they are all from the same moment
second = get_json("/api/v3/ticker/price")
live = {d["symbol"]: float(d["price"]) for d in second} if second else {d["symbol"]: float(d["price"]) for d in first}

a = 2 / (SLOW + 1)
rows = []
for sym, closes in closes_by_sym.items():
    p = live.get(sym)
    if p is None:
        failed.append(sym)
        continue
    e_closed = ema_last(closes, SLOW)              # EMA 800 of the last closed candle
    e_live = a * p + (1 - a) * e_closed            # with the latest price as the forming candle's close
    dist = (p - e_live) / e_live * 100
    rows.append((sym, p, e_live, dist, len(closes)))

if not rows:
    print("No coin could be checked")
    sys.exit(1)

rows.sort(key=lambda r: abs(r[3]))                 # nearest to the EMA 800 first

now_ist = datetime.now(timezone.utc).astimezone(IST).strftime("%d %b %I:%M %p")
print(f"\nAll coins ranked by distance from the hourly EMA {SLOW} ({now_ist} IST)")
print(f"{'#':<4}{'pair':<11}{'price':>16}{'EMA ' + str(SLOW):>16}{'distance':>11}  {'position':<9}{'candles':>8}")
for i, (sym, p, e, d, n) in enumerate(rows, 1):
    print(f"{i:<4}{sym:<11}{fmt(p):>16}{fmt(e):>16}{d:>+10.2f}%  {'above' if d >= 0 else 'below':<9}{n:>8}")

if skipped or failed:
    print("\nNot included:")
    for x in skipped:
        print("  " + x)
    for x in failed:
        print(f"  {x}: could not fetch data this time")

lines = [f"Hourly screener, {now_ist} IST", f"Closest to the 1h EMA {SLOW}", ""]
for i, (sym, p, e, d, n) in enumerate(rows[:TOP_N], 1):
    coin = sym.replace("USDT", "")
    lines.append(f"{i}. {coin}  {fmt(p)}  (EMA {fmt(e)})  {d:+.2f}% {'above' if d >= 0 else 'below'}")
lines.append("")
lines.append(f"Checked {len(rows)} of {len(SYMBOLS)} coins")
left_out = [x.split(":")[0].replace("USDT", "") for x in skipped] + [x.replace("USDT", "") for x in failed]
if left_out:
    lines.append("Not included: " + ", ".join(left_out))
message = "\n".join(lines)

print("\n--- Telegram message ---")
print(message)
if not send_telegram(message):
    sys.exit(1)
