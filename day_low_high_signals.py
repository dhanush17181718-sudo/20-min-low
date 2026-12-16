import os, io, json
import pandas as pd, requests, yfinance as yf

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["TELEGRAM_CHAT_ID"]
SENT_FILE = "sent_signals_dlh.json"
IST = "Asia/Kolkata"
FIRST_LOW_AFTER = "09:30"
SECOND_LOW_AT = "10:30"
WINDOW = 4  # candles = 20 min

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
    p = k - 1
    inside = h[k] <= h[p] and l[k] >= l[p]
    green = c[k] > o[k]
    engulf = green and c[p] < o[p] and c[k] >= o[p] and o[k] <= c[p]
    close_above = green and c[k] > h[p]
    return inside or engulf or close_above

def find_signal(d):
    """Low-side (SELL) logic. Returns (candle_index, break_level) or None."""
    t = d.index.strftime("%H:%M")
    o, h, l, c = d.o.values, d.h.values, d.l.values, d.c.values
    n = len(d)
    idx = [i for i in range(n) if t[i] == SECOND_LOW_AT]
    if not idx or idx[0] == 0:
        return None
    i = idx[0]
    if l[i] >= l[:i].min():
        return None
    if t[int(l[:i].argmin())] < FIRST_LOW_AFTER:
        return None
    pivot = l[i]
    stage, count = 0, 0
    # stage 0: wait reversal 1 | 1: wait new low (<=4 candles)
    # stage 2: wait reversal 2 | 3: wait break of low (<=4 candles)
    for k in range(i + 1, n):
        if stage in (0, 2):
            ext = l[k] < pivot
            if ext:
                pivot = l[k]
            if ext and not reversal(o, h, l, c, k):
                continue
            if reversal(o, h, l, c, k):
                stage += 1
                count = 0
        else:
            count += 1
            if l[k] < pivot:
                if stage == 1:
                    pivot, stage = l[k], 2
                else:
                    return k, pivot
            elif count >= WINDOW:
                return None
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
                new.append(f"🔴 SELL {sym[:-3]}\nBroke low {r[1]:.2f} at {d.index[r[0]].strftime('%H:%M')}")
        # BUY side (day high): flip prices and reuse the same logic
        f = pd.DataFrame({"o": -d.o, "h": -d.l, "l": -d.h, "c": -d.c})
        r = find_signal(f)
        if r:
            key = f"{day}_{sym}_BUY"
            if key not in sent:
                sent.append(key)
                new.append(f"🟢 BUY {sym[:-3]}\nBroke high {-r[1]:.2f} at {d.index[r[0]].strftime('%H:%M')}")
    json.dump(sent[-2000:], open(SENT_FILE, "w"))
    print(f"scanned {len(data)} stocks, {len(new)} new signals")
    if new:
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      data={"chat_id": CHAT, "text": "\n\n".join(new)})

if __name__ == "__main__":
    main()
