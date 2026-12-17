import os, io, json, time, traceback
import pandas as pd, requests, yfinance as yf

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["TELEGRAM_CHAT_ID"]
SENT_FILE = "sent_signals_dlh.json"
IST = "Asia/Kolkata"

WINDOW_START = "09:30"        # step 1: stock must be at the day low/high on a candle
WINDOW_END = "09:40"          #         that starts between these two times
STEP4_WINDOW = 5              # step 4: break the previous low within this many candles
STEP6_WINDOW = 5              # step 6: same (set to None for no limit)
BREAK_BY = "wick"             # steps 4 and 6: "wick" = low/high is broken by the wick or close
                              #                "close" = the candle must CLOSE beyond it
LAST_SIGNAL_TIME = "11:55"    # last signal candle starts 11:55, closes 12:00
OPPOSITE_COLOUR_MODE = "any"  # "any" = any opposite colour candle
                              # "strict" = opposite colour AND closes beyond previous candle's high/low
LIVE_FROM = "09:35"           # bot is active between these IST times (Mon-Fri)
LIVE_TO = "12:15"
LOOP_UNTIL = "12:10"          # the loop stops after this time
MAX_AGE_MIN = 30              # ignore signals that closed more than 30 min ago
MORNING_PING = True           # send one "Bot live" message on the first run of each trading day

INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}
SYMBOL_SOURCE = "not loaded"

FALLBACK = """
360ONE ABB ABCAPITAL ABFRL ACC ADANIENSOL ADANIENT ADANIGREEN ADANIPORTS ADANIPOWER ALKEM AMBER
AMBUJACEM ANGELONE APLAPOLLO APOLLOHOSP ASHOKLEY ASIANPAINT ASTRAL ATGL AUBANK AUROPHARMA
AXISBANK BAJAJ-AUTO BAJAJFINSV BAJAJHLDNG BAJFINANCE BANDHANBNK BANKBARODA BANKINDIA BDL BEL
BHARATFORG BHARTIARTL BHEL BIOCON BLUESTARCO BOSCHLTD BPCL BRITANNIA BSE CAMS CANBK CDSL CESC
CGPOWER CHOLAFIN CIPLA COALINDIA COFORGE COLPAL CONCOR CROMPTON CUMMINSIND CYIENT DABUR
DALBHARAT DELHIVERY DIVISLAB DIXON DLF DMART DRREDDY EICHERMOT ETERNAL EXIDEIND FEDERALBNK
FORTIS GAIL GLENMARK GMRAIRPORT GODREJCP GODREJPROP GRASIM HAL HAVELLS HCLTECH HDFCAMC HDFCBANK
HDFCLIFE HEROMOTOCO HFCL HINDALCO HINDPETRO HINDUNILVR HINDZINC HUDCO ICICIBANK ICICIGI
ICICIPRULI IDEA IDFCFIRSTB IEX IGL INDHOTEL INDIANB INDIGO INDUSINDBK INDUSTOWER INFY INOXWIND
IOC IRCTC IREDA IRFC ITC JINDALSTEL JIOFIN JSWENERGY JSWSTEEL JUBLFOOD KALYANKJIL KAYNES KEI
KFINTECH KOTAKBANK KPITTECH LAURUSLABS LICHSGFIN LICI LODHA LT LTF LTIM LTTS LUPIN M&M M&MFIN
MANAPPURAM MANKIND MARICO MARUTI MAXHEALTH MAZDOCK MCX MFSL MOTHERSON MPHASIS MUTHOOTFIN NATIONALUM
NAUKRI NBCC NCC NESTLEIND NHPC NMDC NTPC NUVAMA NYKAA OBEROIRLTY OFSS OIL ONGC PAGEIND PATANJALI
PAYTM PERSISTENT PETRONET PFC PGEL PHOENIXLTD PIDILITIND PIIND PNB PNBHOUSING POLICYBZR POLYCAB
POWERGRID POWERINDIA PPLPHARMA PRESTIGE RBLBANK RECLTD RELIANCE RVNL SAIL SBICARD SBILIFE SBIN
SHREECEM SHRIRAMFIN SIEMENS SOLARINDS SONACOMS SRF SUNPHARMA SUPREMEIND SUZLON SWIGGY SYNGENE
TATACONSUM TATAELXSI TATAPOWER TATASTEEL TATATECH TCS TECHM TIINDIA TITAGARH TITAN TORNTPHARM
TORNTPOWER TRENT TVSMOTOR ULTRACEMCO UNIONBANK UNITDSPR UNOMINDA UPL VBL VEDL VOLTAS WAAREEENER
WIPRO YESBANK ZYDUSLIFE
""".split()

def get_symbols():
    # 1) live F&O list from NSE, 2) built-in list if NSE blocks us
    global SYMBOL_SOURCE
    try:
        url = "https://archives.nseindia.com/content/fo/fo_mktlots.csv"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        syms = df.iloc[:, 1].astype(str).str.strip().tolist()
        syms = [s for s in syms if s and s.upper() not in INDEX_NAMES and s.upper() != "SYMBOL"]
        if len(syms) > 100:
            SYMBOL_SOURCE = "NSE live list"
            return [s + ".NS" for s in dict.fromkeys(syms)]
    except Exception:
        pass
    SYMBOL_SOURCE = "built-in fallback (NSE list blocked)"
    return [s + ".NS" for s in dict.fromkeys(FALLBACK)]

def reversal(o, h, l, c, k):
    """Reversal candle for the SELL setup: inside bar, bullish engulfing or green candle."""
    p = k - 1
    inside = h[k] <= h[p] and l[k] >= l[p]
    green = c[k] > o[k]
    engulf = green and c[p] < o[p] and c[k] >= o[p] and o[k] <= c[p]
    colour = green and (c[k] > h[p]) if OPPOSITE_COLOUR_MODE == "strict" else green
    return inside or engulf or colour

def find_signal(d):
    """SELL logic (day low). Returns (candle_index, broken_low) or None.
    BUY side is run on flipped prices, so it uses the same code.
    1) at day low on a candle between WINDOW_START and WINDOW_END, else cancelled
    2) a later candle makes a new day low
    3) reversal candle (inside bar / engulfing / opposite colour)
    4) within STEP4_WINDOW candles a candle breaks the previous low (wick or close), else cancelled
    5) reversal candle again
    6) within STEP6_WINDOW candles a candle breaks the previous low (wick or close) -> SIGNAL
    """
    t = d.index.strftime("%H:%M")
    o, h, l, c = d.o.values, d.h.values, d.l.values, d.c.values
    n = len(d)
    anchor = None
    for k in range(1, n):                          # step 1
        if WINDOW_START <= t[k] <= WINDOW_END and l[k] <= l[:k].min():
            anchor = k
            break
    if anchor is None:
        return None                                # setup cancelled
    low = l[anchor]                                # lowest low so far
    stage, deadline = 2, None
    for k in range(anchor + 1, n):
        if stage in (4, 6) and deadline is not None and k > deadline:
            return None                            # too late -> setup cancelled
        # breakdown: wick below the previous low, or (close mode) a close below it
        broke = (l[k] < low) if BREAK_BY == "wick" else (c[k] < low)
        new_low = l[k] < low
        if stage == 2:                             # step 2: new day low
            if new_low:
                stage = 3
        elif stage == 3:                           # step 3: reversal candle
            if reversal(o, h, l, c, k):
                stage = 4
                deadline = k + STEP4_WINDOW if STEP4_WINDOW else None
        elif stage == 4:                           # step 4: break previous low (in time)
            if broke:
                stage = 5
        elif stage == 5:                           # step 5: reversal candle again
            if reversal(o, h, l, c, k):
                stage = 6
                deadline = k + STEP6_WINDOW if STEP6_WINDOW else None
        elif stage == 6:                           # step 6: break previous low -> SIGNAL
            if broke:
                return (k, low) if t[k] <= LAST_SIGNAL_TIME else None
        low = min(low, l[k])
    return None

def fetch(symbols):
    out = {}
    now = pd.Timestamp.now(tz=IST)
    for s in range(0, len(symbols), 100):
        chunk = symbols[s:s + 100]
        try:
            df = yf.download(chunk, period="1d", interval="5m", group_by="ticker",
                             progress=False, threads=True, auto_adjust=False)
        except Exception as e:
            print("download error", e); continue
        if not isinstance(df.columns, pd.MultiIndex):
            df = pd.concat({chunk[0]: df}, axis=1)
        for sym in chunk:
            try:
                x = df[sym].dropna()
                if x.empty: continue
                idx = x.index
                idx = idx.tz_localize("UTC") if idx.tz is None else idx
                x.index = idx.tz_convert(IST)
                d = pd.DataFrame({"o": x["Open"], "h": x["High"],
                                  "l": x["Low"], "c": x["Close"]})
                d = d[d.index + pd.Timedelta(minutes=5) <= now]  # only closed candles
                if len(d) > 5: out[sym] = d
            except Exception:
                pass
    return out

def send_telegram(texts):
    """Send in chunks. Returns number of texts successfully delivered (in order)."""
    delivered, buf, cnt = 0, "", 0
    for tx in texts:
        if len(buf) + len(tx) > 3500 and buf:
            r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                              data={"chat_id": CHAT, "text": buf})
            if not r.ok:
                return delivered
            delivered += cnt
            buf, cnt = "", 0
        buf += tx + "\n\n"
        cnt += 1
    if buf:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                          data={"chat_id": CHAT, "text": buf})
        if r.ok:
            delivered += cnt
    return delivered

def main():
    """One scan. Returns 'closed', 'holiday' or 'ok'."""
    now = pd.Timestamp.now(tz=IST)
    force = os.environ.get("FORCE") == "1"
    hhmm = now.strftime("%H:%M")
    if not force and (now.weekday() >= 5 or not (LIVE_FROM <= hhmm <= LIVE_TO)):
        print(f"{hhmm} Market closed, nothing to do")
        return "closed"
    sent = json.load(open(SENT_FILE)) if os.path.exists(SENT_FILE) else []
    data = fetch(get_symbols())
    today = now.strftime("%Y-%m-%d")
    have_today = any(d.index[-1].strftime("%Y-%m-%d") == today for d in data.values())
    if not force and not have_today and hhmm >= "09:50":
        print(f"{hhmm} No candles for today (market holiday?)")
        return "holiday"

    # one "bot is live" message per trading day
    ping_key = f"{today}_PING"
    if MORNING_PING and ping_key not in sent and have_today:
        msg = (f"✅ Day Low/High bot is live. Scanning {len(data)} F&O stocks "
               f"({SYMBOL_SOURCE}) every 5 min until 12:00.")
        if send_telegram([msg]) == 1:
            sent.append(ping_key)

    verb = "Broke" if BREAK_BY == "wick" else "Closed"
    pending = []   # (key, text)
    for sym, d in data.items():
        day = d.index[-1].strftime("%Y-%m-%d")
        if not force and day != today:      # stale data
            continue
        flip = pd.DataFrame({"o": -d.o, "h": -d.l, "l": -d.h, "c": -d.c})
        for side in ("SELL", "BUY"):
            r = find_signal(d if side == "SELL" else flip)
            if not r:
                continue
            k, lvl = r
            lvl = lvl if side == "SELL" else -lvl
            ts = d.index[k]
            age_min = (now - (ts + pd.Timedelta(minutes=5))).total_seconds() / 60
            if not force and age_min > MAX_AGE_MIN:
                continue
            key = f"{day}_{sym}_{side}"
            if key in sent:
                continue
            icon, word = ("🔴", "below low") if side == "SELL" else ("🟢", "above high")
            pending.append((key, f"{icon} {side} {sym[:-3]}\n"
                                 f"{verb} {word} {lvl:.2f} at {ts.strftime('%H:%M')} "
                                 f"(close {d.c.iloc[k]:.2f})"))
    n_ok = send_telegram([t for _, t in pending]) if pending else 0
    sent += [k for k, _ in pending[:n_ok]]       # mark as sent only if Telegram delivered
    json.dump(sent[-3000:], open(SENT_FILE, "w"))
    print(f"{hhmm} scanned {len(data)} stocks, {len(pending)} new signals, {n_ok} delivered")
    return "ok"

def run_loop():
    """Scan every 5 minutes (at :03, :08, :13 ...) until LOOP_UNTIL."""
    while True:
        now = pd.Timestamp.now(tz=IST)
        if now.weekday() >= 5 or now.strftime("%H:%M") > LOOP_UNTIL:
            print("Outside trading window, stopping")
            break
        status = "error"
        try:
            status = main()
        except Exception:
            traceback.print_exc()
        if status == "holiday":
            break
        now = pd.Timestamp.now(tz=IST)
        nxt = now.floor("5min") + pd.Timedelta(minutes=3)
        if nxt <= now:
            nxt += pd.Timedelta(minutes=5)
        if nxt.strftime("%H:%M") > LOOP_UNTIL:
            print("Last scan done, stopping")
            break
        print("sleeping until", nxt.strftime("%H:%M:%S"), flush=True)
        time.sleep(max(5, (nxt - now).total_seconds()))

if __name__ == "__main__":
    if os.environ.get("LOOP") == "1":
        run_loop()
    else:
        main()
