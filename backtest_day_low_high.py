import time
import pandas as pd, requests, yfinance as yf
from day_low_high_signals import find_signal, get_symbols, IST, TOKEN, CHAT

API = f"https://api.telegram.org/bot{TOKEN}"

def send(text):
    requests.post(f"{API}/sendMessage", data={"chat_id": CHAT, "text": text})
    time.sleep(1.2)

def fetch_60d(symbols):
    out = {}
    now = pd.Timestamp.now(tz=IST)
    for s in range(0, len(symbols), 50):
        chunk = symbols[s:s + 50]
        try:
            df = yf.download(chunk, period="60d", interval="5m", group_by="ticker",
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
                d = d[d.index + pd.Timedelta(minutes=5) <= now]
                if len(d) > 20: out[sym] = d
            except Exception:
                pass
    return out

def main():
    data = fetch_60d(get_symbols())
    rows = []
    for sym, full in data.items():
        for day, d in full.groupby(full.index.date):
            if len(d) < 20:
                continue
            for side in ("SELL", "BUY"):
                x = d if side == "SELL" else pd.DataFrame(
                    {"o": -d.o, "h": -d.l, "l": -d.h, "c": -d.c})
                r = find_signal(x)
                if not r:
                    continue
                k, lvl = r
                lvl = lvl if side == "SELL" else -lvl
                last = d.c.iloc[-1]
                pct = (lvl - last) / lvl * 100 if side == "SELL" else (last - lvl) / lvl * 100
                rows.append(dict(date=str(day), time=d.index[k].strftime("%H:%M"),
                                 symbol=sym[:-3], side=side, level=round(lvl, 2),
                                 eod_pct=round(pct, 2)))
    if not rows:
        send(f"Backtest done on {len(data)} stocks: no signals found.")
        return
    res = pd.DataFrame(rows).sort_values(["date", "time"]).reset_index(drop=True)
    res.to_csv("backtest_signals.csv", index=False)

    days = res.date.nunique()
    summary = (f"📊 Backtest: {len(data)} F&O stocks, {res.date.min()} to {res.date.max()}\n"
               f"Signals: {len(res)} (SELL {sum(res.side=='SELL')}, BUY {sum(res.side=='BUY')}) "
               f"on {days} days\n"
               f"Avg move from signal level to day close: {res.eod_pct.mean():.2f}%\n"
               f"Closed in signal direction: {(res.eod_pct > 0).mean()*100:.0f}%")
    send(summary)

    buf, cur = "", None
    for _, r in res.iterrows():
        if r.date != cur:
            cur = r.date
            buf += f"\n📅 {cur}\n"
        icon = "🔴" if r.side == "SELL" else "🟢"
        buf += f"{icon} {r.time} {r.side} {r.symbol} @ {r.level} (EOD {r.eod_pct:+.2f}%)\n"
        if len(buf) > 3600:
            send(buf); buf = ""
    if buf.strip():
        send(buf)

    with open("backtest_signals.csv", "rb") as f:
        requests.post(f"{API}/sendDocument", data={"chat_id": CHAT}, files={"document": f})

main()
