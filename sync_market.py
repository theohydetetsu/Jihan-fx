import json
from datetime import datetime
import numpy as np
import pandas as pd
import pytz
import requests
import yfinance as yf

FIREBASE_URL = "https://portal-rt-05-default-rtdb.asia-southeast1.firebasedatabase.app/jgfx_v13/market_sync.json"

# Base Score grounded in Central Bank Policy Rates (as of Nov/Dec 2026)
# Formula: round((rate - 2.50) * 15)
CENTRAL_BANK_RATES = {
    "USD": {"rate": 3.88, "bank": "Fed"},
    "EUR": {"rate": 2.50, "bank": "ECB"},
    "GBP": {"rate": 4.00, "bank": "BoE"},
    "JPY": {"rate": 1.25, "bank": "BoJ"},
    "AUD": {"rate": 4.85, "bank": "RBA"},
    "CAD": {"rate": 2.50, "bank": "BoC"},
    "CHF": {"rate": 0.00, "bank": "SNB"},
    "NZD": {"rate": 2.75, "bank": "RBNZ"},
}

ROSTER = [
    ("EURUSD=X", "EUR/USD"),
    ("GBPUSD=X", "GBP/USD"),
    ("USDJPY=X", "USD/JPY"),
    ("AUDUSD=X", "AUD/USD"),
    ("USDCAD=X", "USD/CAD"),
    ("USDCHF=X", "USD/CHF"),
    ("XAUUSD=X", "GOLD (XAU)"),
]


def parse_number(val):
    if not val or str(val).strip() == "":
        return None
    s = str(val).upper().replace(",", ".").replace("−", "-").replace("–", "-").strip()
    mult = 1.0
    if "K" in s:
        mult = 1e3
    elif "M" in s:
        mult = 1e6
    elif "B" in s:
        mult = 1e9
    s_clean = "".join(c for c in s if c.isdigit() or c in [".", "-"])
    try:
        return float(s_clean) * mult if s_clean not in ["", "-", "."] else None
    except Exception:
        return None


def fetch_live_calendar():
    impact = {k: 0 for k in CENTRAL_BANK_RATES.keys()}
    events_log = []
    api_status = "API OFFLINE"
    urls = [
        "https://nfs.faireconomy.media/ff_calendar_thismonth.json",
        "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
        "https://nfs.gweb.io/analytics/calendar/this-month",
    ]
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Referer": "https://www.forexfactory.com/",
    }
    data = None
    for url in urls:
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, list):
                    api_status = "OK"
                    break
        except Exception:
            pass

    if data:
        for raw_ev in data:
            ev = {str(k).lower(): v for k, v in raw_ev.items()}
            curr = str(ev.get("country", ev.get("currency", ""))).upper()
            imp = str(ev.get("impact", ev.get("importance", ""))).upper()
            title = str(ev.get("title", ""))
            if curr in impact and ("HIGH" in imp or "3" in imp):
                raw_a = str(ev.get("actual", "") or "").strip()
                raw_f = str(ev.get("forecast", "") or ev.get("previous", "") or "").strip()
                a = parse_number(raw_a)
                f = parse_number(raw_f)
                pts = 0
                if a is not None and f is not None:
                    is_inverse = any(kw in title.lower() for kw in ["unemployment", "jobless", "claims", "deficit"])
                    if not is_inverse:
                        pts = 10 if a > f else (-10 if a < f else 0)
                    else:
                        pts = 10 if a < f else (-10 if a > f else 0)
                    impact[curr] += pts
                events_log.append({
                    "currency": curr,
                    "title": title,
                    "date": str(ev.get("date", ""))[:16],
                    "actual": raw_a or "-",
                    "forecast": raw_f or "-",
                    "points": pts,
                })

        for k in impact:
            impact[k] = max(-60, min(60, impact[k]))

    return impact, events_log[-25:], api_status


def detect_fvg(df):
    if len(df) < 3:
        return "NONE", 0.0
    c1, c2, c3 = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    if c1["High"] < c3["Low"] and c2["Close"] > c2["Open"]:
        return "BULLISH_FVG", float(c3["Low"])
    if c1["Low"] > c3["High"] and c2["Close"] < c2["Open"]:
        return "BEARISH_FVG", float(c3["High"])
    return "NONE", 0.0


def serialize_candles(df):
    out = []
    for idx, row in df.tail(60).iterrows():
        ts = int(idx.timestamp() * 1000) if hasattr(idx, "timestamp") else 0
        out.append({
            "t": ts,
            "Open": round(float(row["Open"]), 5),
            "High": round(float(row["High"]), 5),
            "Low": round(float(row["Low"]), 5),
            "Close": round(float(row["Close"]), 5),
            "Volume": int(row["Volume"]) if not pd.isna(row["Volume"]) else 0,
        })
    return out


def fetch_pair_data(ticker, name):
    try:
        tk = yf.Ticker(ticker)
        df_h1 = tk.history(period="2mo", interval="1h").ffill()
        if len(df_h1) < 50 and ticker == "XAUUSD=X":
            tk = yf.Ticker("GC=F")
            df_h1 = tk.history(period="2mo", interval="1h").ffill()
        if len(df_h1) < 50:
            return None

        df_m15 = tk.history(period="5d", interval="15m").ffill()
        df_h4 = df_h1.resample("4h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
        df_d1 = df_h1.resample("1d").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()

        fvg_type, fvg_price = detect_fvg(df_h1)
        avg_vol = df_h1["Volume"].rolling(20).mean().iloc[-1]
        curr_vol = df_h1["Volume"].iloc[-1]
        vol_spike = bool(avg_vol > 0 and curr_vol > avg_vol * 1.5)

        swing_high = float(df_h1["High"].rolling(20).max().iloc[-2])
        swing_low = float(df_h1["Low"].rolling(20).min().iloc[-2])

        df_h1["EMA20"] = df_h1["Close"].ewm(span=20, adjust=False).mean()
        df_h1["EMA50"] = df_h1["Close"].ewm(span=50, adjust=False).mean()

        delta = df_h1["Close"].diff()
        gain = delta.where(delta > 0, 0).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        df_h1["RSI"] = 100 - (100 / (1 + gain / (loss + 1e-10)))

        df_h1["MACD"] = df_h1["Close"].ewm(span=12, adjust=False).mean() - df_h1["Close"].ewm(span=26, adjust=False).mean()
        df_h1["Signal"] = df_h1["MACD"].ewm(span=9, adjust=False).mean()

        tr = np.maximum(
            df_h1["High"] - df_h1["Low"],
            np.maximum(np.abs(df_h1["High"] - df_h1["Close"].shift()), np.abs(df_h1["Low"] - df_h1["Close"].shift())),
        )
        df_h1["ATR"] = pd.Series(tr, index=df_h1.index).rolling(14).mean()

        high_diff = df_h1["High"].diff()
        low_diff = df_h1["Low"].shift() - df_h1["Low"]
        df_h1["+DM"] = np.where((high_diff > low_diff) & (high_diff > 0), high_diff, 0.0)
        df_h1["-DM"] = np.where((low_diff > high_diff) & (low_diff > 0), low_diff, 0.0)
        df_h1["+DI"] = 100 * (df_h1["+DM"].ewm(alpha=1 / 14, adjust=False).mean() / (df_h1["ATR"] + 1e-10))
        df_h1["-DI"] = 100 * (df_h1["-DM"].ewm(alpha=1 / 14, adjust=False).mean() / (df_h1["ATR"] + 1e-10))
        df_h1["DX"] = 100 * np.abs(df_h1["+DI"] - df_h1["-DI"]) / (df_h1["+DI"] + df_h1["-DI"] + 1e-10)
        df_h1["ADX"] = df_h1["DX"].ewm(alpha=1 / 14, adjust=False).mean()

        df_h1["BB_MID"] = df_h1["Close"].rolling(20).mean()
        df_h1["BB_STD"] = df_h1["Close"].rolling(20).std()
        df_h1["BB_UP"] = df_h1["BB_MID"] + (2 * df_h1["BB_STD"])
        df_h1["BB_LOW"] = df_h1["BB_MID"] - (2 * df_h1["BB_STD"])

        df_h4["EMA20"] = df_h4["Close"].ewm(span=20, adjust=False).mean()
        df_d1["EMA20"] = df_d1["Close"].ewm(span=20, adjust=False).mean()

        last = df_h1.iloc[-1]
        last_h4 = df_h4.iloc[-1] if not df_h4.empty else last
        last_d1 = df_d1.iloc[-1] if not df_d1.empty else last

        h1_trend = "UP" if last["Close"] > last["EMA20"] else "DOWN"
        h4_trend = "UP" if last_h4["Close"] > last_h4["EMA20"] else "DOWN"
        d1_trend = "UP" if last_d1["Close"] > last_d1["EMA20"] else "DOWN"

        tech_score = 0
        if h1_trend == h4_trend == d1_trend == "UP":
            tech_score += 30
        elif h1_trend == h4_trend == d1_trend == "DOWN":
            tech_score -= 30

        if last["EMA20"] > last["EMA50"]:
            tech_score += 15
        elif last["EMA20"] < last["EMA50"]:
            tech_score -= 15

        if last["MACD"] > last["Signal"]:
            tech_score += 15
        elif last["MACD"] < last["Signal"]:
            tech_score -= 15

        if 40 <= last["RSI"] <= 65 and tech_score > 0:
            tech_score += 10
        elif 35 <= last["RSI"] <= 60 and tech_score < 0:
            tech_score -= 10

        if vol_spike and tech_score > 0:
            tech_score += 15
        elif vol_spike and tech_score < 0:
            tech_score -= 15

        if last["ADX"] > 25:
            tech_score = int(tech_score * 1.3)
            regime = "📈 TRENDING"
        elif last["ADX"] < 20:
            tech_score = int(tech_score * 0.3)
            regime = "⚠️ CHOPPY"
        else:
            regime = "⚡ VOLATILE" if (last["BB_UP"] - last["BB_LOW"]) > (last["ATR"] * 4) else "🔄 NEUTRAL"

        return {
            "TICKER": ticker,
            "NAMA": name,
            "HARGA_SCAN": round(float(last["Close"]), 5),
            "EMA20": round(float(last["EMA20"]), 5),
            "EMA50": round(float(last["EMA50"]), 5),
            "RSI": round(float(last["RSI"]), 2),
            "ADX": round(float(last["ADX"]), 2),
            "REGIME": regime,
            "ATR": round(float(last["ATR"]), 5),
            "MTF": f"{d1_trend} | {h4_trend} | {h1_trend}",
            "TECH_SCORE": int(tech_score),
            "SWING_HIGH": round(swing_high, 5),
            "SWING_LOW": round(swing_low, 5),
            "FVG_TYPE": fvg_type,
            "FVG_PRICE": round(float(fvg_price), 5),
            "candles": {
                "15m": serialize_candles(df_m15 if len(df_m15) >= 20 else df_h1),
                "1h": serialize_candles(df_h1),
                "1d": serialize_candles(df_d1 if len(df_d1) >= 20 else df_h1),
            },
        }
    except Exception as exc:
        print(f"Error fetching {ticker}: {exc}")
        return None


def main():
    cal_impact, events_log, api_status = fetch_live_calendar()
    pairs_data = []
    for ticker, name in ROSTER:
        item = fetch_pair_data(ticker, name)
        if item:
            pairs_data.append(item)

    now_wib = datetime.now(pytz.timezone("Asia/Jakarta"))
    payload = {
        "updatedAt": int(now_wib.timestamp() * 1000),
        "updatedWib": now_wib.strftime("%d %b %Y • %H:%M:%S WIB"),
        "apiStatus": api_status,
        "dataFeedSource": "YFINANCE REAL",
        "baseRates": {k: {"rate": v["rate"], "bank": v["bank"], "baseScore": round((v["rate"] - 2.50) * 15)} for k, v in CENTRAL_BANK_RATES.items()},
        "calImpact": cal_impact,
        "calendarEvents": events_log,
        "pairs": pairs_data,
    }

    resp = requests.put(FIREBASE_URL, json=payload, timeout=20)
    print(f"Firebase sync status: {resp.status_code} | pairs: {len(pairs_data)} | FF API: {api_status}")
    resp.raise_for_status()

    # Save/update monthly snapshot for month-over-month comparison (resets automatically on new YYYY-MM)
    month_key = now_wib.strftime("%Y-%m")
    monthly_url = f"https://portal-rt-05-default-rtdb.asia-southeast1.firebasedatabase.app/jgfx_v13/monthly_history/{month_key}.json"
    total_macro = {
        k: round((v["rate"] - 2.50) * 15) + cal_impact.get(k, 0)
        for k, v in CENTRAL_BANK_RATES.items()
    }
    monthly_payload = {
        "month": month_key,
        "updatedWib": payload["updatedWib"],
        "calImpact": cal_impact,
        "totalMacro": total_macro,
        "baseRates": payload["baseRates"],
        "eventCount": len(events_log),
    }
    m_resp = requests.put(monthly_url, json=monthly_payload, timeout=20)
    print(f"Monthly archive ({month_key}) status: {m_resp.status_code}")


if __name__ == "__main__":
    main()
