"""Stock Radar scanner.

Pulls prices, fundamentals and analyst data from Yahoo Finance (via yfinance)
for every ticker in universe.csv, scores each stock and writes data/data.json
for the PWA.

Three scores, each 0-100 and ranked against the rest of the universe:
  quality     - profitability, cash generation, balance sheet, moat signals
  fear        - how beaten-down and disliked the stock is right now
  inflection  - signs the business is accelerating before the story catches up

Flags:
  on_sale     - high quality + high fear, without value-trap warnings
  inflection  - strong inflection signals on a business of decent quality

Usage:
  python scanner/scan.py                 # full run (needs internet)
  python scanner/scan.py --limit 20      # quick test on the first 20 tickers
  python scanner/scan.py --mock 150      # synthetic data, no internet (for testing)
"""

import argparse
import datetime as dt
import json
import math
import os
import random
import sys
import time

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIVERSE = os.path.join(ROOT, "scanner", "universe.csv")
OUT = os.path.join(ROOT, "data", "data.json")

# ---------------------------------------------------------------- thresholds
ON_SALE_MIN_QUALITY = 65
ON_SALE_MIN_FEAR = 65
INFLECTION_MIN = 75
INFLECTION_MIN_QUALITY = 45

# (metric, weight, higher_is_better, compare_within_sector)
QUALITY = [
    ("roe", 1.0, True, False),
    ("opm", 1.0, True, True),
    ("gm", 0.8, True, True),
    ("gm_stab", 0.7, False, False),
    ("fcf_m", 1.0, True, True),
    ("de", 0.7, False, True),
    ("rev_cagr", 0.8, True, False),
    ("rev_consist", 0.5, True, False),
]
MOAT = [
    ("gm", 1.0, True, True),
    ("gm_stab", 1.0, False, False),
    ("opm_stab", 0.8, False, False),
    ("roe", 1.0, True, False),
]
FEAR = [
    ("dd", 1.0, False, False),
    ("r12", 0.8, False, False),
    ("ma200", 0.6, False, False),
    ("rsi", 0.4, False, False),
    ("net_down", 0.6, True, False),
    ("pe_rel", 0.8, False, False),
    ("upside", 0.5, True, False),
    ("short", 0.4, True, False),
    ("rec", 0.3, True, False),
]
INFLECT = [
    ("accel", 1.2, True, False),
    ("rev90", 1.2, True, False),
    ("revnet", 0.6, True, False),
    ("rev_g", 0.6, True, False),
    ("earn_g", 0.4, True, False),
    ("m_exp", 0.6, True, False),
    ("fwd_g", 0.5, True, False),
    ("r3_rel", 0.3, True, False),
]


# ---------------------------------------------------------------- helpers
def num(x):
    """Float or None (handles NaN, inf, strings, None)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def ratio(a, b):
    a, b = num(a), num(b)
    if a is None or b is None or b == 0:
        return None
    return a / b


def first_row(df, names):
    """First matching row of a yfinance statement, oldest -> newest, NaN dropped."""
    if df is None or getattr(df, "empty", True):
        return None
    for n in names:
        if n in df.index:
            s = pd.to_numeric(df.loc[n], errors="coerce")
            s = s.sort_index()  # columns are dates; oldest first
            return s
    return None


def retry(fn, tries=3):
    for attempt in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - yfinance raises many types
            msg = str(e).lower()
            if "too many" in msg or "rate" in msg or "429" in msg:
                time.sleep(20 * (attempt + 1))
            elif attempt == tries - 1:
                return None
            else:
                time.sleep(2)
    return None


def rsi(close, n=14):
    d = close.diff().dropna()
    if len(d) < n + 1:
        return None
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    if dn.iloc[-1] == 0:
        return 100.0
    rs = up.iloc[-1] / dn.iloc[-1]
    return 100 - 100 / (1 + rs)


def price_metrics(close):
    """Metrics from a daily close series (oldest -> newest)."""
    c = close.dropna()
    if len(c) < 60:
        return {}
    p = float(c.iloc[-1])
    last_year = c.iloc[-252:]
    m = {
        "price": p,
        "dd": p / float(last_year.max()) - 1,
        "r3": p / float(c.iloc[-63]) - 1 if len(c) >= 63 else None,
        "r12": p / float(c.iloc[-252]) - 1 if len(c) >= 252 else None,
        "ma200": p / float(c.iloc[-200:].mean()) - 1 if len(c) >= 200 else None,
        "rsi": rsi(c),
    }
    weekly = c.iloc[-260:].resample("W").last().dropna().iloc[-52:]
    m["spark"] = [float(f"{v:.4g}") for v in weekly]
    return m


# ---------------------------------------------------------------- fetching
def fetch_prices(tickers):
    import yfinance as yf

    closes = {}
    for i in range(0, len(tickers), 50):
        chunk = tickers[i : i + 50]
        df = retry(
            lambda: yf.download(
                chunk, period="2y", interval="1d", auto_adjust=True,
                progress=False, threads=True, group_by="column",
            )
        )
        if df is None or df.empty:
            continue
        close = df["Close"] if "Close" in df else df
        if isinstance(close, pd.Series):
            close = close.to_frame(chunk[0])
        for t in chunk:
            if t in close:
                closes[t] = close[t]
        time.sleep(2)
    return closes


def fetch_one(sym, close, pause):
    import yfinance as yf

    t = yf.Ticker(sym)
    info = retry(lambda: t.info) or {}
    time.sleep(pause)
    r = {"t": sym}
    r.update(price_metrics(close) if close is not None else {})
    if not r.get("price"):
        r["price"] = num(info.get("currentPrice") or info.get("regularMarketPrice"))
    if not r.get("price"):
        return None

    sector = info.get("sector") or "Other"
    fin = sector == "Financial Services"
    r.update({
        "name": info.get("shortName") or info.get("longName") or sym,
        "sector": sector,
        "industry": info.get("industry"),
        "country": info.get("country"),
        "cur": info.get("currency") or info.get("financialCurrency"),
        "mcap": num(info.get("marketCap")),
        "roe": num(info.get("returnOnEquity")),
        "opm": num(info.get("operatingMargins")),
        "gm": None if fin else num(info.get("grossMargins")),
        "fcf_m": None if fin else ratio(info.get("freeCashflow"), info.get("totalRevenue")),
        "de": None if fin else num(info.get("debtToEquity")),
        "rev_g": num(info.get("revenueGrowth")),
        "earn_g": num(info.get("earningsGrowth")),
        "fpe": num(info.get("forwardPE")),
        "short": num(info.get("shortPercentOfFloat")),
        "rec": num(info.get("recommendationMean")),
    })
    if r["gm"] is not None and r["gm"] <= 0:
        r["gm"] = None  # banks/insurers often report 0
    n_an = num(info.get("numberOfAnalystOpinions")) or 0
    tgt = num(info.get("targetMeanPrice"))
    cur_px = num(info.get("currentPrice")) or r["price"]
    r["upside"] = (tgt / cur_px - 1) if (tgt and cur_px and n_an >= 3) else None
    r["n_an"] = int(n_an)

    # ---- annual statements: growth consistency, margin stability
    inc = retry(lambda: t.income_stmt)
    time.sleep(pause)
    rev = first_row(inc, ["Total Revenue", "Operating Revenue"])
    gp = first_row(inc, ["Gross Profit"])
    op = first_row(inc, ["Operating Income", "EBIT"])
    fy_rev_g = fy_opm = None
    if rev is not None:
        rv = rev.dropna()
        rv = rv[rv > 0]
        if len(rv) >= 2:
            yoy = rv.pct_change().dropna()
            fy_rev_g = float(yoy.iloc[-1])
            r["rev_consist"] = float((yoy > 0).mean())
        if len(rv) >= 3:
            r["rev_cagr"] = float((rv.iloc[-1] / rv.iloc[0]) ** (1 / (len(rv) - 1)) - 1)
        if gp is not None and not fin:
            gm = (gp / rev).dropna()
            gm = gm[(gm > 0) & (gm <= 1)]
            if len(gm) >= 3:
                r["gm_stab"] = float(gm.std())
                r["gm_hist"] = [round(float(v), 3) for v in gm]
        if op is not None:
            om = (op / rev).dropna()
            if len(om) >= 3:
                r["opm_stab"] = float(om.std())
            if len(om):
                fy_opm = float(om.iloc[-1])
    if r["opm"] is not None and fy_opm is not None:
        r["m_exp"] = r["opm"] - fy_opm

    # ---- quarterly revenue: is growth accelerating?
    q = retry(lambda: t.quarterly_income_stmt)
    time.sleep(pause)
    qrev = first_row(q, ["Total Revenue", "Operating Revenue"])
    if qrev is not None:
        qv = qrev.dropna().iloc[::-1]  # newest first
        if len(qv) >= 6 and qv.iloc[4] > 0 and qv.iloc[5] > 0:
            g0 = qv.iloc[0] / qv.iloc[4] - 1
            g1 = qv.iloc[1] / qv.iloc[5] - 1
            r["accel"], r["g_prev"], r["g_now"] = float(g0 - g1), float(g1), float(g0)
    if "accel" not in r and r["rev_g"] is not None and fy_rev_g is not None:
        r["accel"], r["g_prev"], r["g_now"] = r["rev_g"] - fy_rev_g, fy_rev_g, r["rev_g"]

    # ---- analyst estimate revisions
    tr = retry(lambda: t.eps_trend)
    time.sleep(pause)
    if tr is not None and not tr.empty:
        chg = []
        for per in ("0y", "+1y"):
            if per in tr.index:
                now, ago = num(tr.loc[per, "current"]), num(tr.loc[per].get("90daysAgo"))
                if now is not None and ago:
                    chg.append(max(-1.0, min(1.0, (now - ago) / abs(ago))))
        if chg:
            r["rev90"] = float(np.mean(chg))
        if "0y" in tr.index and "+1y" in tr.index:
            e0, e1 = num(tr.loc["0y", "current"]), num(tr.loc["+1y", "current"])
            if e0 and e0 > 0 and e1 is not None:
                r["fwd_g"] = e1 / e0 - 1
    rv_ = retry(lambda: t.eps_revisions)
    time.sleep(pause)
    if rv_ is not None and not rv_.empty:
        up = sum(num(rv_.loc[p].get("upLast30days")) or 0 for p in ("0y", "+1y") if p in rv_.index)
        dn = sum(num(rv_.loc[p].get("downLast30days")) or 0 for p in ("0y", "+1y") if p in rv_.index)
        if up + dn > 0:
            r["revnet"] = (up - dn) / (up + dn)
            r["rev_up"], r["rev_dn"] = int(up), int(dn)

    # ---- rating changes in the last 90 days
    ud = retry(lambda: t.upgrades_downgrades)
    time.sleep(pause)
    if ud is not None and not ud.empty and "Action" in ud:
        idx = pd.to_datetime(ud.index, utc=True, errors="coerce")
        recent = ud[idx >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=90)]
        acts = recent["Action"].astype(str).str.lower()
        r["downs"], r["ups"] = int((acts == "down").sum()), int((acts == "up").sum())
        r["net_down"] = r["downs"] - r["ups"]
    return r


def mock_rows(n):
    """Synthetic stocks with realistic-ish ranges, for testing without internet."""
    rnd = random.Random(7)
    sectors = ["Technology", "Healthcare", "Industrials", "Consumer Cyclical",
               "Consumer Defensive", "Financial Services", "Energy", "Communication Services"]
    rows = []
    base = pd.Timestamp("2026-12-04")
    for i in range(n):
        sec = rnd.choice(sectors)
        fin = sec == "Financial Services"
        drift = rnd.gauss(0.0, 0.0012)
        px = 100 * np.exp(np.cumsum(np.random.default_rng(i).normal(drift, 0.018, 504)))
        close = pd.Series(px, index=pd.bdate_range(end=base, periods=504))
        r = {"t": f"MOCK{i}" + (".DE" if i % 2 else ""), "name": f"Sample Co {i}",
             "sector": sec, "industry": "Sample industry", "country": "Germany" if i % 2 else "United States",
             "cur": "EUR" if i % 2 else "USD", "mcap": rnd.uniform(5e9, 2e12)}
        r.update(price_metrics(close))
        g = rnd.uniform(-0.1, 0.4)
        r.update({
            "roe": rnd.uniform(-0.1, 0.5), "opm": rnd.uniform(-0.05, 0.45),
            "gm": None if fin else rnd.uniform(0.15, 0.85), "fcf_m": None if fin else rnd.uniform(-0.05, 0.35),
            "de": None if fin else rnd.uniform(0, 250), "rev_g": g, "earn_g": rnd.uniform(-0.3, 0.8),
            "fpe": rnd.uniform(8, 60), "short": rnd.uniform(0, 0.08) if i % 2 == 0 else None,
            "rec": rnd.uniform(1.4, 3.4), "upside": rnd.uniform(-0.1, 0.5), "n_an": rnd.randint(3, 40),
            "rev_consist": rnd.choice([0.33, 0.67, 1.0]), "rev_cagr": rnd.uniform(-0.05, 0.3),
            "gm_stab": None if fin else rnd.uniform(0.003, 0.08), "opm_stab": rnd.uniform(0.005, 0.1),
            "m_exp": rnd.uniform(-0.05, 0.08), "g_prev": g - rnd.uniform(-0.15, 0.2),
            "rev90": rnd.uniform(-0.25, 0.35), "fwd_g": rnd.uniform(-0.1, 0.5),
            "revnet": rnd.uniform(-1, 1), "rev_up": rnd.randint(0, 12), "rev_dn": rnd.randint(0, 12),
            "downs": rnd.randint(0, 4), "ups": rnd.randint(0, 3),
        })
        r["g_now"] = g
        r["accel"] = g - r["g_prev"]
        r["net_down"] = r["downs"] - r["ups"]
        rows.append(r)
    return rows


# ---------------------------------------------------------------- scoring
def pct_rank(s, higher, group=None):
    """Percentile 0..1 (1 = best). Blends in a within-sector rank when the sector has 6+ values."""
    g = s.rank(pct=True, ascending=higher)
    if group is None:
        return g
    sec = s.groupby(group).transform(
        lambda x: x.rank(pct=True, ascending=higher) if x.notna().sum() >= 6 else x * np.nan
    )
    return g.where(sec.isna(), 0.5 * g + 0.5 * sec)


def composite(df, spec):
    total_w = sum(w for _, w, _, _ in spec)
    num_ = pd.Series(0.0, index=df.index)
    den = pd.Series(0.0, index=df.index)
    pcts = {}
    for m, w, hi, by_sector in spec:
        if m not in df:
            continue
        p = pct_rank(df[m].astype(float), hi, df["sector"] if by_sector else None)
        pcts[m] = p
        ok = p.notna()
        num_[ok] += w * p[ok]
        den[ok] += w
    cov = den / total_w
    raw = num_ / den.replace(0, np.nan)
    # shrink toward the middle when we have little data
    score = 0.5 + (raw - 0.5) * (cov / 0.7).clip(upper=1)
    score = (score * 100).where(cov >= 0.35)
    return score.round(0), cov, pcts


def pctfmt(v, sign=False):
    return f"{v * 100:+.0f}%" if sign else f"{v * 100:.0f}%"


REASONS = {
    "roe": lambda r: f"Return on equity {pctfmt(r['roe'])}",
    "opm": lambda r: f"Operating margin {pctfmt(r['opm'])}",
    "gm": lambda r: f"Gross margin {pctfmt(r['gm'])}",
    "gm_stab": lambda r: "Gross margin steady for years (pricing power)",
    "opm_stab": lambda r: "Operating margin steady for years",
    "fcf_m": lambda r: f"Free cash flow {pctfmt(r['fcf_m'])} of revenue",
    "de": lambda r: f"Low debt (debt/equity {r['de'] / 100:.1f}x)",
    "rev_cagr": lambda r: f"Revenue up {pctfmt(r['rev_cagr'])} a year",
    "rev_consist": lambda r: "Revenue grew every year",
    "dd": lambda r: f"{pctfmt(-r['dd'])} below its 52-week high",
    "r12": lambda r: f"{pctfmt(r['r12'], True)} over 12 months",
    "ma200": lambda r: f"{pctfmt(-r['ma200'])} under its 200-day average",
    "rsi": lambda r: f"Oversold (RSI {r['rsi']:.0f})",
    "net_down": lambda r: f"{r['downs']} analyst downgrades in 90 days",
    "pe_rel": lambda r: f"Forward P/E {r['fpe']:.1f}, {pctfmt(1 - r['pe_rel'])} below sector",
    "upside": lambda r: f"Analyst target {pctfmt(r['upside'], True)} above price",
    "short": lambda r: f"Short interest {pctfmt(r['short'])} of float",
    "rec": lambda r: f"Analysts lukewarm (rating {r['rec']:.1f} of 5)",
    "accel": lambda r: f"Revenue growth sped up from {pctfmt(r['g_prev'])} to {pctfmt(r['g_now'])}",
    "rev90": lambda r: f"EPS estimates {pctfmt(r['rev90'], True)} in 90 days",
    "revnet": lambda r: f"{r.get('rev_up', 0)} estimate raises vs {r.get('rev_dn', 0)} cuts (30 days)",
    "rev_g": lambda r: f"Revenue growing {pctfmt(r['rev_g'])}",
    "earn_g": lambda r: f"Earnings growing {pctfmt(r['earn_g'])}",
    "m_exp": lambda r: f"Margin expanding {r['m_exp'] * 100:+.1f} pts",
    "fwd_g": lambda r: f"Next-year EPS expected {pctfmt(r['fwd_g'], True)}",
    "r3_rel": lambda r: "Price starting to outperform (3 months)",
}

# a reason is only shown when the raw value actually supports the claim
SANITY = {
    "roe": lambda v: v > 0.12, "opm": lambda v: v > 0.12, "gm": lambda v: v > 0.35,
    "fcf_m": lambda v: v > 0.08, "de": lambda v: v < 80, "rev_cagr": lambda v: v > 0.04,
    "rev_consist": lambda v: v >= 0.99, "dd": lambda v: v < -0.15, "r12": lambda v: v < -0.05,
    "ma200": lambda v: v < -0.03, "rsi": lambda v: v < 40, "net_down": lambda v: v > 0,
    "pe_rel": lambda v: v < 0.9, "upside": lambda v: v > 0.1, "short": lambda v: v > 0.03,
    "rec": lambda v: v > 2.4, "accel": lambda v: v > 0.02, "rev90": lambda v: v > 0.03,
    "revnet": lambda v: v > 0.2, "rev_g": lambda v: v > 0.08, "earn_g": lambda v: v > 0.1,
    "m_exp": lambda v: v > 0.01, "fwd_g": lambda v: v > 0.1, "r3_rel": lambda v: v > 0.03,
    "gm_stab": lambda v: v < 0.02, "opm_stab": lambda v: v < 0.03,
}


def reasons(row, pcts, spec, k=3):
    cands = []
    for m, w, _, _ in spec:
        p = pcts.get(m)
        v = row.get(m)
        if p is None or v is None or pd.isna(p[row.name]) or (isinstance(v, float) and math.isnan(v)):
            continue
        if p[row.name] < 0.7 or not SANITY.get(m, lambda _: True)(v):
            continue
        try:
            cands.append((p[row.name] * w, REASONS[m](row)))
        except (KeyError, TypeError, ValueError):
            continue
    cands.sort(reverse=True)
    return [c[1] for c in cands[:k]]


def warnings(r):
    w = []
    g = lambda k: (None if r.get(k) is None or (isinstance(r.get(k), float) and math.isnan(r.get(k))) else r.get(k))  # noqa: E731
    if g("rev90") is not None and g("rev90") < -0.1:
        w.append(f"Estimates being cut ({pctfmt(g('rev90'), True)} in 90 days)")
    if g("rev_g") is not None and g("rev_g") < -0.05:
        w.append(f"Revenue shrinking ({pctfmt(g('rev_g'), True)})")
    if g("de") is not None and g("de") > 200:
        w.append(f"High debt (debt/equity {g('de') / 100:.1f}x)")
    if g("fcf_m") is not None and g("fcf_m") < 0:
        w.append("Burning cash (negative free cash flow)")
    if g("opm") is not None and g("opm") < 0:
        w.append("Operating at a loss")
    return w


def score(rows):
    df = pd.DataFrame(rows).set_index("t", drop=False)
    for col in ["fpe", "r3", "sector"]:
        if col not in df:
            df[col] = np.nan
    fpe = df["fpe"].where(df["fpe"] > 0)
    df["pe_rel"] = fpe / fpe.groupby(df["sector"]).transform("median")
    df["r3_rel"] = df["r3"] - df["r3"].median()

    df["q"], df["q_cov"], qp = composite(df, QUALITY)
    df["m"], _, _ = composite(df, MOAT)
    df["f"], _, fp = composite(df, FEAR)
    df["i"], _, ip = composite(df, INFLECT)

    out = []
    for _, row in df.iterrows():
        r = {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in row.items()}
        warn = warnings(r)
        flags = []
        q, f, i = r["q"], r["f"], r["i"]
        trap = any(x.startswith(("Estimates", "Revenue shrinking", "Burning", "Operating at")) for x in warn)
        if q is not None and f is not None and q >= ON_SALE_MIN_QUALITY and f >= ON_SALE_MIN_FEAR and not trap:
            flags.append("on_sale")
        if i is not None and q is not None and i >= INFLECTION_MIN and q >= INFLECTION_MIN_QUALITY:
            flags.append("inflection")
        out.append({
            "t": r["t"], "n": r.get("name"), "s": r.get("sector"), "ind": r.get("industry"),
            "c": r.get("country"), "r": r.get("region"), "cur": r.get("cur"),
            "p": r.get("price"), "mc": r.get("mcap"),
            "q": q, "m": r["m"], "f": f, "i": i, "cov": round(r["q_cov"] or 0, 2),
            "flags": flags, "warn": warn,
            "why": {"q": reasons(row, qp, QUALITY), "f": reasons(row, fp, FEAR), "i": reasons(row, ip, INFLECT)},
            "k": {k: (round(r[k], 4) if isinstance(r.get(k), float) else r.get(k)) for k in [
                "roe", "opm", "gm", "fcf_m", "de", "rev_g", "rev_cagr", "earn_g", "fpe", "dd", "r12",
                "ma200", "rsi", "upside", "short", "rec", "n_an", "accel", "g_now", "g_prev", "rev90",
                "fwd_g", "m_exp", "downs", "ups", "rev_up", "rev_dn"] if r.get(k) is not None},
            "gmh": r.get("gm_hist"),
            "sp": r.get("spark"),
        })
    return out


def merge_history(stocks, today):
    """Remember when each flag first appeared, and mark flags that are new since the last run."""
    prev = {}
    try:
        with open(OUT) as fh:
            old_payload = json.load(fh)
        if not old_payload.get("demo"):
            prev = {s["t"]: s for s in old_payload.get("stocks", [])}
    except (OSError, ValueError):
        pass
    for s in stocks:
        old = prev.get(s["t"], {})
        since = old.get("since", {})
        s["since"] = {fl: since.get(fl, today) for fl in s["flags"]}
        s["new"] = [fl for fl in s["flags"] if fl not in old.get("flags", [])] if prev else []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", type=int, default=0, help="generate N synthetic stocks instead of fetching")
    ap.add_argument("--limit", type=int, default=0, help="only scan the first N tickers")
    ap.add_argument("--pause", type=float, default=0.4, help="seconds between Yahoo requests")
    args = ap.parse_args()

    today = dt.date.today().isoformat()
    if args.mock:
        rows = mock_rows(args.mock)
        for r in rows:
            r["region"] = "EU" if r["t"].endswith(".DE") else "US"
    else:
        uni = pd.read_csv(UNIVERSE)
        if args.limit:
            uni = uni.head(args.limit)
        region = dict(zip(uni["ticker"], uni["region"]))
        tickers = list(uni["ticker"])
        print(f"Downloading prices for {len(tickers)} tickers…", flush=True)
        closes = fetch_prices(tickers)
        rows, failed = [], []
        for n, sym in enumerate(tickers, 1):
            r = None
            try:
                r = fetch_one(sym, closes.get(sym), args.pause)
            except Exception as e:  # noqa: BLE001
                print(f"  {sym}: {e}", flush=True)
            if r:
                r["region"] = region[sym]
                rows.append(r)
            else:
                failed.append(sym)
            if n % 25 == 0:
                print(f"  {n}/{len(tickers)} done", flush=True)
        print(f"Fetched {len(rows)} stocks, {len(failed)} failed: {', '.join(failed[:30])}", flush=True)
        if len(rows) < max(10, len(tickers) * 0.3):
            print("Too few stocks fetched — Yahoo may be blocking. Keeping the previous data.json.")
            sys.exit(1)

    stocks = score(rows)
    merge_history(stocks, today)
    stocks.sort(key=lambda s: -((s["q"] or 0) + (s["f"] or 0) + (s["i"] or 0)))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    payload = {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "demo": bool(args.mock),
        "thresholds": {"on_sale": [ON_SALE_MIN_QUALITY, ON_SALE_MIN_FEAR],
                       "inflection": [INFLECTION_MIN, INFLECTION_MIN_QUALITY]},
        "stocks": stocks,
    }
    with open(OUT, "w") as fh:
        json.dump(payload, fh, separators=(",", ":"), allow_nan=False)
    n_sale = sum("on_sale" in s["flags"] for s in stocks)
    n_inf = sum("inflection" in s["flags"] for s in stocks)
    print(f"Wrote {len(stocks)} stocks — {n_sale} on sale, {n_inf} inflecting → {OUT}")


if __name__ == "__main__":
    main()
