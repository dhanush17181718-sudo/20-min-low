import os, time
import pandas as pd, requests, yfinance as yf
from day_low_high_signals import reversal, IST, TOKEN, CHAT, FIRST_LOW_AFTER, SECOND_LOW_AT, WINDOW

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

def trace(d, sign, mode):
    """sign=1: SELL side (lows). sign=-1: BUY side (prices flipped, so highs)."""
    P = lambda v: sign * v
    word = "low" if sign == 1 else "high"
    log = []
    t = d.index.strftime("%H:%M")
    o, h, l, c = d.o.values, d.h.values, d.l.values, d.c.values
    n = len(d)
    if mode == "exact":
        idx = [k for k in range(n) if t[k] == SECOND_LOW_AT]
        if not idx or idx[0] == 0:
            return log + [f"FAIL: no {SECOND_LOW_AT} candle in data"]
        i = idx[0]
        if l[i] >= l[:i].min():
            return log + [f"FAIL: {SECOND_LOW_AT} candle {word} {P(l[i]):.2f} did NOT make a new day {word} "
                          f"(earlier day {word} {P(l[:i].min()):.2f})"]
    else:
        i = next((k for k in range(1, n) if t[k] >= SECOND_LOW_AT and l[k] < l[:k].min()), None)
        if i is None:
            return log + [f"FAIL: no new day {word} at or after {SECOND_LOW_AT}"]
    pt = t[int(l[:i].argmin())]
    log.append(f"{t[i]} anchor: new day {word} {P(l[i]):.2f} (previous day {word} was at {pt})")
    if pt < FIRST_LOW_AFTER:
        return log + [f"FAIL: previous day {word} was before {FIRST_LOW_AFTER}"]
    pivot, stage, count = l[i], 0, 0
    names = {0: "waiting reversal #1", 1: "waiting new extreme", 2: "waiting reversal #2", 3: "waiting break"}
    for k in range(i + 1, n):
        if stage in (0, 2):
            ext = l[k] < pivot
            rev = reversal(o, h, l, c, k)
            if ext:
                pivot = l[k]; log.append(f"{t[k]} extended {word} to {P(pivot):.2f}")
            if ext and not rev:
                continue
            if rev:
                stage += 1; count = 0
                log.append(f"{t[k]} reversal candle #{1 if stage == 1 else 2} OK")
        else:
            count += 1
            if l[k] < pivot:
                if stage == 1:
                    pivot, stage = l[k], 2
                    log.append(f"{t[k]} new {word} {P(pivot):.2f} (candle {count} of 4)")
                else:
                    return log + [f"{t[k]} ✅ SIGNAL: broke {P(pivot):.2f}"]
            elif count >= WINDOW:
                return log + [f"{t[k]} FAIL: 4 candles passed, no new {word}/break (stage: {names[stage]})"]
    return log + [f"End of data. Stuck at: {names[stage]}"]

def main():
    day = pd.Timestamp(DAY)
    x = yf.download(SYMBOL + ".NS", start=DAY, end=str((day + pd.Timedelta(days=1)).date()),
                    interval="5m", progress=False, auto_adjust=False)
    if isinstance(x.columns, pd.MultiIndex):
        x.columns = x.columns.get_level_values(0)
    if x.empty:
        send(f"❌ Yahoo returned NO 5m data for {SYMBOL}.NS on {DAY}. This is why it was missed.")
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
    out = []
    for name, dd, sign in (("BUY (day high)", flip, -1), ("SELL (day low)", d, 1)):
        for mode in ("exact", "relaxed"):
            title = "exact 10:30 candle" if mode == "exact" else "first new extreme from 10:30 onwards"
            out.append(f"\n=== {name} | {title} ===")
            out += trace(dd, sign, mode)
    send("\n".join(out))

main()
