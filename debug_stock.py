import os, time
import pandas as pd, requests, yfinance as yf
from day_low_high_signals import reversal, IST, TOKEN, CHAT, START_TIME, LAST_SIGNAL_TIME

SYMBOL = os.environ.get("SYMBOL", "SWIGGY").upper().strip()
DAY = os.environ.get("DAY", "2026-12-11").strip()
API = f"https://api.telegram.org/bot{TOKEN}/sendMessage"

def send(text):
    buf = ""
    for line in text.split("\n"):
        if len(buf) + len(line) > 3800:
            requests.post(API, data={"chat_id": CHAT, "text": buf}); time.sleep(1.2); buf = ""
        buf += line + "\n"
    if buf.strip():
        requests.post(API, data={"chat_id": CHAT, "text": buf}); time.sleep(1.2)

def trace(d, sign):
    """sign=1: SELL side (day low). sign=-1: BUY side (flipped prices, day high)."""
    P = lambda v: sign * v
    w = "low" if sign == 1 else "high"
    way = "below" if sign == 1 else "above"
    t = d.index.strftime("%H:%M")
    o, h, l, c = d.o.values, d.h.values, d.l.values, d.c.values
    n = len(d)
    idx = [k for k in range(n) if t[k] == START_TIME]
    if not idx or idx[0] == 0:
        return [f"FAIL step 1: no {START_TIME} candle in data"]
    i = idx[0]
    if l[i] > l[:i].min():
        return [f"FAIL step 1: {START_TIME} candle {w} {P(l[i]):.2f} is NOT at the day {w} "
                f"(earlier day {w} {P(l[:i].min()):.2f})"]
    log = [f"{t[i]} step 1 OK: at day {w} {P(l[i]):.2f}"]
    low, stage = l[i], 2
    wait = {2: f"step 2 (new day {w})", 3: "step 3 (reversal candle)",
            4: f"step 4 (close {way} the {w})", 5: "step 5 (reversal candle)",
            6: f"step 6 (close {way} the {w})"}
    for k in range(i + 1, n):
        broke_close = c[k] < low
        new_low = l[k] < low
        if stage == 2:
            if new_low:
                stage = 3; log.append(f"{t[k]} step 2 OK: new day {w} {P(l[k]):.2f}")
        elif stage == 3:
            if reversal(o, h, l, c, k):
                stage = 4; log.append(f"{t[k]} step 3 OK: reversal candle")
        elif stage == 4:
            if broke_close:
                stage = 5; log.append(f"{t[k]} step 4 OK: closed {way} {P(low):.2f} (close {P(c[k]):.2f})")
        elif stage == 5:
            if reversal(o, h, l, c, k):
                stage = 6; log.append(f"{t[k]} step 5 OK: reversal candle")
        elif stage == 6:
            if broke_close:
                if t[k] <= LAST_SIGNAL_TIME:
                    return log + [f"{t[k]} ✅ step 6 OK: closed {way} {P(low):.2f} -> SIGNAL"]
                return log + [f"{t[k]} step 6 happened but after {LAST_SIGNAL_TIME}"]
        low = min(low, l[k])
    return log + [f"End of data. Still waiting for {wait[stage]}"]

def main():
    day = pd.Timestamp(DAY)
    x = yf.download(SYMBOL + ".NS", start=DAY, end=str((day + pd.Timedelta(days=1)).date()),
                    interval="5m", progress=False, auto_adjust=False)
    if isinstance(x.columns, pd.MultiIndex):
        x.columns = x.columns.get_level_values(0)
    if x.empty:
        send(f"❌ Yahoo returned NO 5m data for {SYMBOL}.NS on {DAY}.")
        return
    idx = x.index.tz_localize("UTC") if x.index.tz is None else x.index
    x.index = idx.tz_convert(IST)
    d = pd.DataFrame({"o": x["Open"], "h": x["High"], "l": x["Low"], "c": x["Close"]})
    d = d[d.index.strftime("%Y-%m-%d") == DAY]
    msg = [f"🔍 {SYMBOL} {DAY}: {len(d)} candles ({d.index[0].strftime('%H:%M')} to {d.index[-1].strftime('%H:%M')})",
           "time O H L C"]
    for ts, r in d.iterrows():
        msg.append(f"{ts.strftime('%H:%M')} {r.o:.2f} {r.h:.2f} {r.l:.2f} {r.c:.2f}")
    send("\n".join(msg))
    flip = pd.DataFrame({"o": -d.o, "h": -d.l, "l": -d.h, "c": -d.c})
    out = ["=== SELL (day low) ==="] + trace(d, 1) + ["", "=== BUY (day high) ==="] + trace(flip, -1)
    send("\n".join(out))

main()
