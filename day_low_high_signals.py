import os, io, json
import pandas as pd, requests, yfinance as yf

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["TELEGRAM_CHAT_ID"]
SENT_FILE = "sent_signals_dlh.json"
IST = "Asia/Kolkata"

START_TIME = "09:30"          # this candle must be at the day low/high (step 1)
LAST_SIGNAL_TIME = "15:25"    # latest candle start time allowed for a signal
OPPOSITE_COLOUR_MODE = "any"  # "any" = any opposite colour candle
                              # "strict" = opposite colour AND closes beyond previous candle's high/low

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
    BUY side is run on flipped prices, so it uses the same code."""
    t = d.index.strftime("%H:%M")
    o, h, l, c = d.o.values, d.h.values, d.l.values, d.c.values
    n = len(d)
    idx = [k for k in range(n) if t[k] == START_TIME]
    if not idx or idx[0] == 0:
        return None
    i = idx[0]
    if l[i] > l[:i].min():        # step 1: 9:30 candle must be at the day low
        return None
    low = l[i]                    # lowest low so far
    stage = 2                     # the step we are waiting for
    for k in range(i + 1, n):
        broke_close = c[k] < low  # closes below the lowest low before this candle
        new_low = l[k] < low
        if stage == 2:            # step 2: new day low
            if new_low:
                stage = 3
        elif stage == 3:          # step 3: reversal candle
            if reversal(o, h, l, c, k):
                stage = 4
        elif stage == 4:          # step 4: breaks previous low and closes below
            if broke_close:
                stage = 5
        elif stage == 5:          # step 5: reversal candle again
            if reversal(o, h, l, c, k):
                stage = 6
        elif stage == 6:          # step 6: closes below previous low -> SIGNAL
            if broke_close:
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

def main():
    sent = json.load(open(SENT_FILE)) if os.path.exists(SENT_FILE) else []
    data = fetch(get_symbols())
    new = []
    for sym, d in data.items():
        day = d.index[-1].strftime("%Y-%m-%d")
        # SELL side (day low)
        r = find_signal(d)
        if r:
            key = f"{day}_{sym}_SELL"
            if key not in sent:
                sent.append(key)
                new.append(f"🔴 SELL {sym[:-3]}\nClosed below low {r[1]:.2f} at {d.index[r[0]].strftime('%H:%M')} (close {d.c.iloc[r[0]]:.2f})")
        # BUY side (day high): flip prices and reuse the same logic
        f = pd.DataFrame({"o": -d.o, "h": -d.l, "l": -d.h, "c": -d.c})
        r = find_signal(f)
        if r:
            key = f"{day}_{sym}_BUY"
            if key not in sent:
                sent.append(key)
                new.append(f"🟢 BUY {sym[:-3]}\nClosed above high {-r[1]:.2f} at {d.index[r[0]].strftime('%H:%M')} (close {d.c.iloc[r[0]]:.2f})")
    json.dump(sent[-2000:], open(SENT_FILE, "w"))
    print(f"scanned {len(data)} stocks, {len(new)} new signals")
    if new:
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      data={"chat_id": CHAT, "text": "\n\n".join(new)})

if __name__ == "__main__":
    main()
