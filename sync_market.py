import math
from datetime import datetime
import numpy as np
import pandas as pd
import pytz
import requests
import yfinance as yf

FIREBASE_URL = "https://portal-rt-05-default-rtdb.asia-southeast1.firebasedatabase.app/jgfx_v13/market_sync.json"
CANDLES_URL = "https://portal-rt-05-default-rtdb.asia-southeast1.firebasedatabase.app/jgfx_v13/candles.json"

CENTRAL_BANK_RATES = {
    "USD": {"rate": 3.88, "bank": "Fed"},
    "EUR": {"rate": 2.50, "bank": "ECB"},
    "GBP": {"rate": 4.00, "bank": "BoE"},
    "JPY": {"rate": 1.25, "bank": "BoJ"},
    "AUD": {"rate": 4.85, "bank": "RBA"},
    "CAD": {"rate": 2.75, "bank": "BoC"},
    "CHF": {"rate": 0.00, "bank": "SNB"},
    "NZD": {"rate": 2.75, "bank": "RBNZ"},
}

ROSTER = [
    ("EURUSD=X", "EUR/USD", "EURUSD"),
    ("GBPUSD=X", "GBP/USD", "GBPUSD"),
    ("USDJPY=X", "USD/JPY", "USDJPY"),
    ("AUDUSD=X", "AUD/USD", "AUDUSD"),
    ("USDCAD=X", "USD/CAD", "USDCAD"),
    ("USDCHF=X", "USD/CHF", "USDCHF"),
    ("NZDUSD=X", "NZD/USD", "NZDUSD"),
    ("XAUUSD=X", "GOLD (XAU)", "XAUUSD"),
]


def sanitize_json(obj):
    if isinstance(obj, dict):
        return {k: sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_json(v) for v in obj]
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    return obj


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


def fetch_dxy():
    dxy = {"price": 0.0, "chgPct": 0.0, "trend": "NEUTRAL"}
    try:
        tk = yf.Ticker("DX-Y.NYB")
        df_d = tk.history(period="2mo", interval="1d").ffill()
        df_i = tk.history(period="5d", interval="15m").ffill()
        if len(df_d) >= 20:
            ema20 = float(df_d["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
            prev_c = float(df_d["Close"].iloc[-2])
            last_c = float(df_i["Close"].iloc[-1]) if len(df_i) >= 1 else float(df_d["Close"].iloc[-1])
            chg = ((last_c - prev_c) / prev_c) * 100 if prev_c else 0.0
            dxy = {
                "price": round(last_c, 2),
                "chgPct": round(chg, 2),
                "trend": "BULLISH" if last_c > ema20 else "BEARISH",
            }
    except Exception:
        pass
    return dxy


def fetch_us10y():
    us10y = {"price": 0.0, "chgPct": 0.0, "trend": "NEUTRAL"}
    try:
        tk = yf.Ticker("^TNX")
        df_d = tk.history(period="2mo", interval="1d").ffill()
        if len(df_d) >= 20:
            ema20 = float(df_d["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
            prev_c = float(df_d["Close"].iloc[-2])
            last_c = float(df_d["Close"].iloc[-1])
            chg = ((last_c - prev_c) / prev_c) * 100 if prev_c else 0.0
            us10y = {
                "price": round(last_c, 2),
                "chgPct": round(chg, 2),
                "trend": "BULLISH" if last_c > ema20 else "BEARISH",
            }
    except Exception:
        pass
    return us10y


def fmt_tv_val(val, scale="", unit=""):
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return "-"
    try:
        num = float(val)
        s = f"{num:g}"
        sc = str(scale or "").strip()
        un = str(unit or "").strip()
        return f"{s}{sc}{un}"
    except Exception:
        return str(val)


def fetch_tradingview_calendar():
    now_utc = datetime.now(pytz.UTC)
    month_start = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end_dt = now_utc + pd.Timedelta(days=10)
    url = "https://economic-calendar.tradingview.com/events"
    headers = {
        "Origin": "https://www.tradingview.com",
        "Referer": "https://www.tradingview.com/",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
    }
    params = {
        "from": month_start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "to": end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "countries": "US,EU,GB,JP,AU,CA,CH,NZ",
    }
    country_to_curr = {
        "US": "USD", "EU": "EUR", "GB": "GBP", "JP": "JPY",
        "AU": "AUD", "CA": "CAD", "CH": "CHF", "NZ": "NZD",
    }
    resp = requests.get(url, headers=headers, params=params, timeout=20)
    if resp.status_code != 200:
        return None
    raw = resp.json()
    rows = raw.get("result", []) if isinstance(raw, dict) else []
    if not rows:
        return None

    impact = {k: 0 for k in CENTRAL_BANK_RATES.keys()}
    events_log = []
    for ev in rows:
        imp = ev.get("importance")
        if imp != 1:
            continue
        curr = str(ev.get("currency") or country_to_curr.get(str(ev.get("country", "")).upper(), "")).upper()
        if curr not in impact:
            continue
        title = str(ev.get("title", "")).strip()
        scale = str(ev.get("scale") or "")
        unit = str(ev.get("unit") or "")
        a = ev.get("actual")
        f = ev.get("forecast") if ev.get("forecast") is not None else ev.get("previous")
        pts = 0
        if a is not None and f is not None:
            try:
                af, ff = float(a), float(f)
                is_inverse = any(kw in title.lower() for kw in ["unemployment", "jobless", "claims", "deficit"])
                if not is_inverse:
                    pts = 10 if af > ff else (-10 if af < ff else 0)
                else:
                    pts = 10 if af < ff else (-10 if af > ff else 0)
                impact[curr] += pts
            except Exception:
                pass
        events_log.append({
            "currency": curr,
            "title": title,
            "date": str(ev.get("date", "")),
            "actual": fmt_tv_val(a, scale, unit),
            "forecast": fmt_tv_val(f, scale, unit),
            "points": pts,
        })

    for k in impact:
        impact[k] = max(-60, min(60, impact[k]))
    return impact, events_log[-100:], "TV_OK"


def fetch_live_calendar():
    tv_res = None
    try:
        tv_res = fetch_tradingview_calendar()
    except Exception as exc:
        print(f"TradingView calendar fallback: {exc}")

    if tv_res:
        impact_tv, events_tv, status_tv = tv_res
        now_utc = datetime.now(pytz.UTC)
        has_missing_past = False
        for ev in events_tv:
            if ev.get("actual") == "-" and ev.get("date"):
                try:
                    ev_dt = pd.to_datetime(ev["date"], utc=True)
                    if (now_utc - ev_dt).total_seconds() > 180:
                        has_missing_past = True
                        break
                except Exception:
                    pass
        if not has_missing_past:
            return tv_res
        # Enrich missing past actuals from FF JSON if available
        try:
            ff_urls = [
                f"https://nfs.faireconomy.media/ff_calendar_thisweek.json?t={int(now_utc.timestamp())}",
            ]
            for u in ff_urls:
                r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
                if r.status_code == 200 and isinstance(r.json(), list):
                    ff_map = {}
                    for item in r.json():
                        ev_l = {str(k).lower(): v for k, v in item.items()}
                        c = str(ev_l.get("country", ev_l.get("currency", ""))).upper()
                        t = str(ev_l.get("title", "")).strip().lower()
                        a_raw = str(ev_l.get("actual", "") or "").strip()
                        if c and t and a_raw:
                            ff_map[(c, t)] = a_raw
                    for ev in events_tv:
                        if ev.get("actual") == "-":
                            match_a = ff_map.get((ev["currency"], ev["title"].lower()))
                            if match_a:
                                ev["actual"] = match_a
                                a_num = parse_number(match_a)
                                f_num = parse_number(ev.get("forecast"))
                                if a_num is not None and f_num is not None:
                                    is_inv = any(kw in ev["title"].lower() for kw in ["unemployment", "jobless", "claims", "deficit"])
                                    pts = (10 if a_num < f_num else (-10 if a_num > f_num else 0)) if is_inv else (10 if a_num > f_num else (-10 if a_num < f_num else 0))
                                    ev["points"] = pts
                                    impact_tv[ev["currency"]] = max(-60, min(60, impact_tv.get(ev["currency"], 0) + pts))
        except Exception:
            pass
        return impact_tv, events_tv, status_tv

    impact = {k: 0 for k in CENTRAL_BANK_RATES.keys()}
    events_log = []
    api_status = "API OFFLINE"
    ts_bust = int(datetime.now().timestamp())
    urls = [
        f"https://nfs.faireconomy.media/ff_calendar_thisweek.json?t={ts_bust}",
        f"https://nfs.faireconomy.media/ff_calendar_thismonth.json?t={ts_bust}",
        "https://nfs.gweb.io/analytics/calendar/this-month",
    ]
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Referer": "https://www.forexfactory.com/",
    }
    merged = {}
    for url in urls:
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            if resp.status_code == 200:
                chunk = resp.json()
                if isinstance(chunk, list):
                    api_status = "OK"
                    for item in chunk:
                        ev_l = {str(k).lower(): v for k, v in item.items()}
                        key = (
                            str(ev_l.get("country", ev_l.get("currency", ""))).upper(),
                            str(ev_l.get("title", "")).strip(),
                            str(ev_l.get("date", ""))[:16],
                        )
                        existing = merged.get(key)
                        has_actual = bool(str(ev_l.get("actual", "") or "").strip())
                        if existing is None or (has_actual and not str(existing.get("actual", "") or "").strip()):
                            merged[key] = ev_l
        except Exception:
            pass
    data = list(merged.values()) if merged else None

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
                    "date": str(ev.get("date", "")),
                    "actual": raw_a or "-",
                    "forecast": raw_f or "-",
                    "points": pts,
                })

        for k in impact:
            impact[k] = max(-60, min(60, impact[k]))

    return impact, events_log[-100:], api_status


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
    for idx, row in df.tail(55).iterrows():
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


def fetch_pair_data(ticker, name, key):
    try:
        tk = yf.Ticker(ticker)
        df_h1 = tk.history(period="2mo", interval="1h").ffill()
        if len(df_h1) < 50 and ticker == "XAUUSD=X":
            tk = yf.Ticker("GC=F")
            df_h1 = tk.history(period="2mo", interval="1h").ffill()
        if len(df_h1) < 50:
            return None, None

        df_m15 = tk.history(period="5d", interval="15m").ffill()
        if len(df_m15) < 25:
            df_m15 = df_h1
        df_h4 = df_h1.resample("4h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
        df_d1 = df_h1.resample("1d").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()

        # Higher-Timeframe D1 & W1 RSI (prevents selling into weekly oversold or buying weekly overbought)
        d1_rsi, w1_rsi = 50.0, 50.0
        try:
            df_1y = tk.history(period="1y", interval="1d").ffill()
            if len(df_1y) >= 20:
                d1_d = df_1y["Close"].diff()
                d1_g = d1_d.where(d1_d > 0, 0).rolling(14).mean()
                d1_l = (-d1_d.where(d1_d < 0, 0)).rolling(14).mean()
                d1_r = 100 - (100 / (1 + d1_g / (d1_l + 1e-10)))
                if not pd.isna(d1_r.iloc[-1]):
                    d1_rsi = float(d1_r.iloc[-1])
                df_w1 = df_1y["Close"].resample("W").last().dropna()
                if len(df_w1) >= 16:
                    w1_d = df_w1.diff()
                    w1_g = w1_d.where(w1_d > 0, 0).rolling(14).mean()
                    w1_l = (-w1_d.where(w1_d < 0, 0)).rolling(14).mean()
                    w1_r = 100 - (100 / (1 + w1_g / (w1_l + 1e-10)))
                    if not pd.isna(w1_r.iloc[-1]):
                        w1_rsi = float(w1_r.iloc[-1])
        except Exception:
            pass

        # M15 Sniper Engine (4x faster than H1 for Limit Order Station)
        m15_fvg_type, m15_fvg_price = detect_fvg(df_m15)
        m15_ema20 = float(df_m15["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
        m15_tr = np.maximum(
            df_m15["High"] - df_m15["Low"],
            np.maximum(np.abs(df_m15["High"] - df_m15["Close"].shift()), np.abs(df_m15["Low"] - df_m15["Close"].shift())),
        )
        m15_atr = float(pd.Series(m15_tr, index=df_m15.index).rolling(14).mean().iloc[-1])
        if math.isnan(m15_atr) or m15_atr <= 0:
            m15_atr = float((df_m15["High"] - df_m15["Low"]).iloc[-1])
        m15_swing_high = float(df_m15["High"].rolling(20).max().iloc[-2])
        m15_swing_low = float(df_m15["Low"].rolling(20).min().iloc[-2])
        m15_close = float(df_m15["Close"].iloc[-1])

        m15_delta = df_m15["Close"].diff()
        m15_gain = m15_delta.where(m15_delta > 0, 0).rolling(14).mean()
        m15_loss = (-m15_delta.where(m15_delta < 0, 0)).rolling(14).mean()
        m15_rsi_s = 100 - (100 / (1 + m15_gain / (m15_loss + 1e-10)))
        m15_rsi = float(m15_rsi_s.iloc[-1]) if not pd.isna(m15_rsi_s.iloc[-1]) else 50.0

        m15_low14 = df_m15["Low"].rolling(14).min()
        m15_high14 = df_m15["High"].rolling(14).max()
        stoch_s = 100 * (df_m15["Close"] - m15_low14) / ((m15_high14 - m15_low14) + 1e-10)
        stoch_k = float(stoch_s.rolling(3).mean().iloc[-1]) if not pd.isna(stoch_s.rolling(3).mean().iloc[-1]) else 50.0

        m15_bb_mid = df_m15["Close"].rolling(20).mean()
        m15_bb_std = df_m15["Close"].rolling(20).std()
        m15_bb_up = m15_bb_mid + (2 * m15_bb_std)
        m15_bb_low = m15_bb_mid - (2 * m15_bb_std)
        m15_bb_span = float((m15_bb_up - m15_bb_low).iloc[-1])
        m15_bb_pos = float((m15_close - m15_bb_low.iloc[-1]) / m15_bb_span) if m15_bb_span > 0 else 0.5
        dist_ema_atr = float((m15_close - m15_ema20) / m15_atr) if m15_atr > 0 else 0.0

        # Asian Session Range (05:00-14:00 WIB = 22:00-07:00 UTC) & Liquidity Sweep
        asian_high = float(m15_swing_high)
        asian_low = float(m15_swing_low)
        sweep = "NONE"
        try:
            idx_utc = df_m15.index.tz_convert("UTC") if df_m15.index.tzinfo else df_m15.index.tz_localize("UTC")
            asian_mask = (idx_utc.hour >= 22) | (idx_utc.hour < 7)
            df_asian = df_m15[asian_mask].tail(36)
            if len(df_asian) >= 4:
                asian_high = float(df_asian["High"].max())
                asian_low = float(df_asian["Low"].min())
                recent3 = df_m15.tail(3)
                if (recent3["Low"].min() < asian_low) and (m15_close > asian_low):
                    sweep = "BULL_SWEEP"
                elif (recent3["High"].max() > asian_high) and (m15_close < asian_high):
                    sweep = "BEAR_SWEEP"
        except Exception:
            pass

        # Market Structure (BOS / CHoCH) & Order Block (OB) on M15
        struct_tag = "RANGE"
        ob_price = m15_ema20
        try:
            m15_ema50 = float(df_m15["Close"].ewm(span=50, adjust=False).mean().iloc[-1])
            prev_sh = float(df_m15["High"].iloc[-22:-3].max())
            prev_sl = float(df_m15["Low"].iloc[-22:-3].min())
            if m15_close > prev_sh:
                struct_tag = "CHOCH_BULL" if m15_close < m15_ema50 or last["EMA20"] < last["EMA50"] else "BOS_BULL"
                bull_obs = df_m15.iloc[-12:-1][df_m15.iloc[-12:-1]["Close"] < df_m15.iloc[-12:-1]["Open"]]
                if len(bull_obs):
                    ob_price = float((bull_obs.iloc[-1]["Open"] + bull_obs.iloc[-1]["Low"]) / 2.0)
            elif m15_close < prev_sl:
                struct_tag = "CHOCH_BEAR" if m15_close > m15_ema50 or last["EMA20"] > last["EMA50"] else "BOS_BEAR"
                bear_obs = df_m15.iloc[-12:-1][df_m15.iloc[-12:-1]["Close"] > df_m15.iloc[-12:-1]["Open"]]
                if len(bear_obs):
                    ob_price = float((bear_obs.iloc[-1]["Open"] + bear_obs.iloc[-1]["High"]) / 2.0)
        except Exception:
            pass

        # Shock Candle Guard (> 2.5x M15 ATR in last 2 candles)
        shock_candle = False
        shock_mid = m15_close
        try:
            last2 = df_m15.tail(2)
            ranges = (last2["High"] - last2["Low"]).values
            if len(ranges) and m15_atr > 0 and max(ranges) > (m15_atr * 2.5):
                shock_candle = True
                idx_max = int(np.argmax(ranges))
                c_shock = last2.iloc[idx_max]
                shock_mid = float((c_shock["High"] + c_shock["Low"]) / 2.0)
        except Exception:
            pass

        fvg_type, fvg_price = detect_fvg(df_h1)
        avg_vol = df_h1["Volume"].rolling(20).mean().iloc[-1]
        curr_vol = df_h1["Volume"].iloc[-1]
        rvol = float(curr_vol / avg_vol) if avg_vol and avg_vol > 0 else 1.0
        vol_spike = bool(rvol > 1.5)

        tp_series = (df_h1["High"] + df_h1["Low"] + df_h1["Close"]) / 3.0
        vol_sum20 = df_h1["Volume"].rolling(20).sum().iloc[-1]
        vwap = float((tp_series * df_h1["Volume"]).rolling(20).sum().iloc[-1] / vol_sum20) if vol_sum20 and vol_sum20 > 0 else float(df_h1["Close"].iloc[-1])

        hl_span = (df_h1["High"] - df_h1["Low"]).replace(0, np.nan)
        mf_mult = ((df_h1["Close"] - df_h1["Low"]) - (df_h1["High"] - df_h1["Close"])) / hl_span
        mf_vol = mf_mult.fillna(0) * df_h1["Volume"]
        cmf = float(mf_vol.rolling(20).sum().iloc[-1] / vol_sum20) if vol_sum20 and vol_sum20 > 0 else 0.0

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

        h1_bb_span = float(last["BB_UP"] - last["BB_LOW"])
        bb_pos = float((last["Close"] - last["BB_LOW"]) / h1_bb_span) if h1_bb_span > 0 else 0.5

        if last["ADX"] > 25:
            tech_score = int(tech_score * 1.3)
            regime = "📈 TRENDING"
        elif last["ADX"] < 20:
            tech_score = int(tech_score * 0.3)
            regime = "⚠️ CHOPPY"
        else:
            regime = "⚡ VOLATILE" if (last["BB_UP"] - last["BB_LOW"]) > (last["ATR"] * 4) else "🔄 NEUTRAL"

        # Anti-Pucuk / Anti-Lembah Exhaustion Penalty (M15/H1 + D1/W1 Macro Guard)
        if tech_score > 0 and (m15_rsi >= 70 or last["RSI"] >= 70 or d1_rsi >= 72 or w1_rsi >= 75 or m15_bb_pos >= 0.92 or dist_ema_atr >= 1.6):
            penalty = 35 if (m15_rsi >= 75 or w1_rsi >= 75 or dist_ema_atr >= 2.2) else 25
            tech_score -= penalty
        elif tech_score < 0 and (m15_rsi <= 30 or last["RSI"] <= 30 or d1_rsi <= 28 or w1_rsi <= 25 or m15_bb_pos <= 0.08 or dist_ema_atr <= -1.6):
            penalty = 35 if (m15_rsi <= 25 or w1_rsi <= 25 or dist_ema_atr <= -2.2) else 25
            tech_score += penalty

        summary = {
            "KEY": key,
            "TICKER": ticker,
            "NAMA": name,
            "HARGA_SCAN": round(m15_close, 5),
            "EMA20": round(float(last["EMA20"]), 5),
            "M15_EMA20": round(m15_ema20, 5),
            "M15_ATR": round(m15_atr, 5),
            "M15_SWING_HIGH": round(m15_swing_high, 5),
            "M15_SWING_LOW": round(m15_swing_low, 5),
            "M15_FVG_TYPE": m15_fvg_type,
            "M15_FVG_PRICE": round(float(m15_fvg_price), 5),
            "EMA50": round(float(last["EMA50"]), 5),
            "VWAP": round(vwap, 5),
            "CMF": round(cmf, 2),
            "RVOL": round(rvol, 2),
            "VOL_SPIKE": vol_spike,
            "RSI": round(float(last["RSI"]), 2),
            "M15_RSI": round(m15_rsi, 2),
            "D1_RSI": round(d1_rsi, 2),
            "W1_RSI": round(w1_rsi, 2),
            "STOCH_K": round(stoch_k, 2),
            "BB_POS": round(bb_pos, 3),
            "M15_BB_POS": round(m15_bb_pos, 3),
            "DIST_EMA_ATR": round(dist_ema_atr, 2),
            "ASIAN_HIGH": round(asian_high, 5),
            "ASIAN_LOW": round(asian_low, 5),
            "SWEEP": sweep,
            "SHOCK_CANDLE": shock_candle,
            "SHOCK_MID": round(shock_mid, 5),
            "STRUCT": struct_tag,
            "OB_PRICE": round(ob_price, 5),
            "ADX": round(float(last["ADX"]), 2),
            "REGIME": regime,
            "ATR": round(float(last["ATR"]), 5),
            "MTF": f"{d1_trend} | {h4_trend} | {h1_trend}",
            "TECH_SCORE": int(tech_score),
            "SWING_HIGH": round(swing_high, 5),
            "SWING_LOW": round(swing_low, 5),
            "FVG_TYPE": fvg_type,
            "FVG_PRICE": round(float(fvg_price), 5),
        }
        candles = {
            "15m": serialize_candles(df_m15 if len(df_m15) >= 20 else df_h1),
            "1h": serialize_candles(df_h1),
            "1d": serialize_candles(df_d1 if len(df_d1) >= 20 else df_h1),
        }
        return summary, candles
    except Exception as exc:
        print(f"Error fetching {ticker}: {exc}")
        return None, None


def main():
    cal_impact, events_log, api_status = fetch_live_calendar()
    dxy = fetch_dxy()
    us10y = fetch_us10y()
    pairs_summary = []
    candles_map = {}

    for ticker, name, key in ROSTER:
        item, c_data = fetch_pair_data(ticker, name, key)
        if item:
            pairs_summary.append(item)
            if c_data:
                candles_map[key] = c_data

    if not pairs_summary:
        raise RuntimeError("No FX pairs fetched from yfinance; aborting overwrite.")

    now_wib = datetime.now(pytz.timezone("Asia/Jakarta"))
    payload = sanitize_json({
        "updatedAt": int(now_wib.timestamp() * 1000),
        "updatedWib": now_wib.strftime("%d %b %Y • %H:%M:%S WIB"),
        "apiStatus": api_status,
        "dataFeedSource": "YFINANCE REAL",
        "dxy": dxy,
        "us10y": us10y,
        "baseRates": {k: {"rate": v["rate"], "bank": v["bank"], "baseScore": round((v["rate"] - 2.50) * 15)} for k, v in CENTRAL_BANK_RATES.items()},
        "calImpact": cal_impact,
        "calendarEvents": events_log,
        "pairs": pairs_summary,
    })

    resp = requests.put(FIREBASE_URL, json=payload, timeout=25)
    print(f"Firebase FX summary sync: {resp.status_code} | pairs: {len(pairs_summary)} | DXY: {dxy['price']}")
    resp.raise_for_status()

    c_resp = requests.put(CANDLES_URL, json=sanitize_json(candles_map), timeout=30)
    print(f"Firebase FX candles sync: {c_resp.status_code} | count: {len(candles_map)}")
    c_resp.raise_for_status()

    month_key = now_wib.strftime("%Y-%m")
    monthly_url = f"https://portal-rt-05-default-rtdb.asia-southeast1.firebasedatabase.app/jgfx_v13/monthly_history/{month_key}.json"
    total_macro = {
        k: round((v["rate"] - 2.50) * 15) + cal_impact.get(k, 0)
        for k, v in CENTRAL_BANK_RATES.items()
    }
    monthly_payload = sanitize_json({
        "month": month_key,
        "updatedWib": payload["updatedWib"],
        "calImpact": cal_impact,
        "totalMacro": total_macro,
        "baseRates": payload["baseRates"],
        "eventCount": len(events_log),
    })
    requests.put(monthly_url, json=monthly_payload, timeout=20)


if __name__ == "__main__":
    main()
