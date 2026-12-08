"""Colectare date: lista de companii, preturi, stiri."""
import datetime as dt
import io
import os
import re
import time

import pandas as pd
import requests
from zoneinfo import ZoneInfo

from core.db import DATA_DIR

UA = {"User-Agent": "Mozilla/5.0 (BursaAI personal research app)"}
NY = ZoneInfo("America/New_York")

SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
NDX_URL = "https://en.wikipedia.org/wiki/Nasdaq-100"
UNIVERSE_CSV = os.path.join(DATA_DIR, "universe.csv")
BENCHMARK = "SPY"

# ---------------------------------------------------------------- universe


def _read_tables(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    return pd.read_html(io.StringIO(r.text))


def _clean_col(c):
    if isinstance(c, tuple):
        c = c[-1]
    return re.sub(r"\[.*?\]", "", str(c)).strip()


def _find_table(tables, sym_cols, name_cols, min_rows=90):
    for t in tables:
        cols = [_clean_col(c) for c in t.columns]
        s = next((c for c in cols if c in sym_cols), None)
        n = next((c for c in cols if c in name_cols), None)
        if s and n and len(t) >= min_rows:
            t = t.copy()
            t.columns = cols
            t = t.loc[:, ~pd.Index(cols).duplicated()]
            sector = next((c for c in t.columns if "Sector" in c), None)
            return pd.DataFrame({
                "ticker": t[s].astype(str).str.strip().str.replace(".", "-", regex=False),
                "name": t[n].astype(str).str.strip(),
                "sector": t[sector].astype(str) if sector else "",
            })
    raise RuntimeError("tabelul de companii nu a fost gasit")


def _nasdaq100_from_nasdaq():
    """Lista oficiala de pe site-ul Nasdaq."""
    r = requests.get("https://api.nasdaq.com/api/quote/list-type/nasdaq100",
                     headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                              "Accept": "application/json, text/plain, */*"},
                     timeout=30)
    r.raise_for_status()
    js = r.json()
    rows = (js.get("data") or {}).get("data", {}).get("rows") or []
    df = pd.DataFrame([{"ticker": str(x.get("symbol", "")).strip().replace(".", "-"),
                        "name": str(x.get("companyName", "")).strip(), "sector": ""}
                       for x in rows if x.get("symbol")])
    if len(df) < 90:
        raise RuntimeError("raspuns incomplet de la Nasdaq")
    return df


def _nasdaq100_from_wikipedia():
    tables = _read_tables(NDX_URL)
    return _find_table(tables, {"Ticker", "Symbol"}, {"Company", "Security"})


def load_universe(log, max_age_days=7):
    """S&P 500 + NASDAQ 100, cu cache local reimprospatat saptamanal."""
    fresh = (os.path.exists(UNIVERSE_CSV) and
             time.time() - os.path.getmtime(UNIVERSE_CSV) < max_age_days * 86400)
    if fresh:
        return pd.read_csv(UNIVERSE_CSV)
    try:
        sp = _find_table(_read_tables(SP500_URL), {"Symbol", "Ticker"}, {"Security", "Company"})
        sp["indici"] = "S&P 500"
    except Exception as e:
        if os.path.exists(UNIVERSE_CSV):
            log(f"Nu am putut actualiza lista S&P 500 ({e}); folosesc lista salvata.")
            return pd.read_csv(UNIVERSE_CSV)
        raise RuntimeError(f"Nu am putut descarca lista companiilor din S&P 500: {e}")

    parts, nd_ok = [sp], False
    for name, fn in (("Nasdaq.com", _nasdaq100_from_nasdaq),
                     ("Wikipedia", _nasdaq100_from_wikipedia)):
        try:
            nd = fn()
            nd["indici"] = "NASDAQ 100"
            parts.append(nd)
            nd_ok = True
            log(f"Lista NASDAQ 100 luata de pe {name}: {len(nd)} companii.")
            break
        except Exception as e:
            log(f"NASDAQ 100 nu s-a putut lua de pe {name} ({e}).")
    if not nd_ok:
        log("Continui doar cu S&P 500 (oricum contine majoritatea companiilor din NASDAQ 100).")

    both = pd.concat(parts)
    uni = (both.groupby("ticker", as_index=False)
           .agg({"name": "first", "sector": lambda x: next((s for s in x if s), ""),
                 "indici": lambda x: " + ".join(sorted(set(x)))}))
    os.makedirs(DATA_DIR, exist_ok=True)
    uni.to_csv(UNIVERSE_CSV, index=False)
    if not nd_ok:  # reincearca maine, nu peste o saptamana
        old = time.time() - (max_age_days - 1) * 86400
        os.utime(UNIVERSE_CSV, (old, old))
    log(f"Lista de companii actualizata: {len(uni)} companii.")
    return uni


# ------------------------------------------------------------------ prices


def download_prices(con, tickers, log, period="6mo"):
    import yfinance as yf

    rows = []
    tickers = list(dict.fromkeys(tickers))
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        log(f"Descarc preturi {i + 1}-{i + len(chunk)} din {len(tickers)}...")
        try:
            df = yf.download(chunk, period=period, interval="1d", auto_adjust=False,
                             group_by="column", threads=True, progress=False)
        except Exception as e:
            log(f"  eroare la descarcare: {e}")
            continue
        if df is None or df.empty:
            continue
        o, c, v = df["Open"], df["Close"], df["Volume"]
        if isinstance(o, pd.Series):
            o, c, v = o.to_frame(chunk[0]), c.to_frame(chunk[0]), v.to_frame(chunk[0])
        for t in c.columns:
            sub = pd.DataFrame({"open": o[t], "close": c[t], "volume": v[t]}).dropna(subset=["close"])
            for d, r in sub.iterrows():
                rows.append((str(t), d.strftime("%Y-%m-%d"), float(r["open"]),
                             float(r["close"]), float(r["volume"] or 0)))
    con.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?)", rows)
    con.commit()
    log(f"Preturi salvate: {len(rows)} randuri.")


def is_complete(date_str, now=None):
    """O zi de tranzactionare e completa daca a trecut de 16:20 ora New York."""
    now = now or dt.datetime.now(NY)
    d = dt.date.fromisoformat(date_str)
    return d < now.date() or (d == now.date() and now.time() >= dt.time(16, 20))


def last_complete_day(con):
    dates = [r[0] for r in con.execute(
        "SELECT date FROM prices WHERE ticker=? ORDER BY date DESC LIMIT 10", (BENCHMARK,))]
    for d in dates:
        if is_complete(d):
            return d
    return None


def close_matrix(con, days=70):
    df = pd.read_sql_query(
        "SELECT ticker, date, close FROM prices WHERE date >= date('now', ?)",
        con, params=(f"-{days * 2} days",))
    if df.empty:
        return pd.DataFrame()
    return df.pivot(index="date", columns="ticker", values="close").sort_index()


# -------------------------------------------------------------------- news

GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_QUERIES = [
    '"stock market"',
    '(earnings OR "quarterly results" OR guidance)',
    '("Federal Reserve" OR "interest rates" OR inflation)',
    '(tariffs OR sanctions OR "export controls")',
    '(semiconductor OR chipmaker OR "artificial intelligence")',
    '(oil OR OPEC OR "energy prices")',
    '(merger OR acquisition OR buyout)',
    '(FDA OR "drug approval" OR "clinical trial")',
    '(layoffs OR antitrust OR lawsuit OR "chief executive")',
]


GNEWS_QUERIES = [
    "stock market", "Wall Street stocks", "earnings results guidance",
    "Federal Reserve interest rates inflation", "tariffs sanctions export controls",
    "semiconductor chip stocks", "oil prices OPEC", "merger acquisition deal",
    "FDA approval drug", "layoffs antitrust lawsuit CEO", "China economy markets",
    "Europe markets ECB", "geopolitics war markets",
]


def _gnews_query(q, timespan):
    """Google News RSS: gratuit, fara cont, stiri din toata lumea in limba engleza."""
    import xml.etree.ElementTree as ET
    r = requests.get("https://news.google.com/rss/search",
                     params={"q": f"{q} when:{timespan}", "hl": "en-US", "gl": "US",
                             "ceid": "US:en"},
                     headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                     timeout=20)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        src = it.find("source")
        source = (src.text or "").strip() if src is not None else ""
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3].strip()
        out.append({"title": title, "url": it.findtext("link"), "source": source,
                    "seen": it.findtext("pubDate")})
    return out


def _gdelt_query(q, timespan, maxrecords):
    params = {"query": f"{q} sourcelang:english", "mode": "artlist", "format": "json",
              "maxrecords": maxrecords, "timespan": timespan, "sort": "hybridrel"}
    r = requests.get(GDELT, params=params, headers=UA, timeout=20)
    try:
        return r.json().get("articles", [])
    except Exception:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:120]!r}")


def fetch_news(cfg, log, company_queries=()):
    out = []
    ts = cfg["news_timespan"]

    # 1. Google News: teme generale + companiile care s-au miscat cel mai mult azi
    n_ok, last_err = 0, ""
    for q in list(GNEWS_QUERIES) + list(company_queries):
        try:
            out.extend(_gnews_query(q, ts))
            n_ok += 1
        except Exception as e:
            last_err = str(e)
        time.sleep(0.5)
    total = len(GNEWS_QUERIES) + len(company_queries)
    log(f"Google News: {len(out)} articole din {n_ok}/{total} cautari."
        + (f" Ultima eroare: {last_err}" if last_err else ""))

    # 2. GDELT (se opreste dupa doua esecuri la rand, ca sa nu piarda timp)
    n_before, fails = len(out), 0
    for i, q in enumerate(GDELT_QUERIES):
        if fails >= 2:
            log("GDELT nu raspunde acum; trec mai departe fara el.")
            break
        if i:
            time.sleep(6)  # GDELT cere ~5 secunde intre cereri
        try:
            arts = _gdelt_query(q, ts, 150)
            fails = 0
        except Exception as e:
            fails += 1
            log(f"GDELT eroare ({q}): {e}")
            continue
        for a in arts:
            out.append({"title": (a.get("title") or "").strip(), "url": a.get("url"),
                        "source": a.get("domain"), "seen": a.get("seendate")})
    log(f"GDELT: {len(out) - n_before} articole.")

    key = cfg.get("finnhub_api_key")
    if key:
        try:
            r = requests.get("https://finnhub.io/api/v1/news",
                             params={"category": "general", "token": key}, timeout=30)
            items = r.json()
            for a in items:
                out.append({"title": a.get("headline", "").strip(), "url": a.get("url"),
                            "source": a.get("source"),
                            "seen": dt.datetime.fromtimestamp(a.get("datetime", 0)).isoformat()})
            log(f"Finnhub: {len(items)} articole.")
        except Exception as e:
            log(f"Finnhub a dat eroare: {e}")
    return dedupe(out)


def dedupe(items):
    seen_url, seen_title, out = set(), set(), []
    for a in items:
        if not a["title"] or not a["url"]:
            continue
        key = re.sub(r"[^a-z0-9]", "", a["title"].lower())[:80]
        if a["url"] in seen_url or key in seen_title:
            continue
        seen_url.add(a["url"])
        seen_title.add(key)
        out.append(a)
    return out


# --------------------------------------------------- headline -> companies

_SUFFIX = re.compile(
    r"(,?\s+(Inc\.?|Incorporated|Corporation|Corp\.?|Company|Co\.?|Holdings?|Group|"
    r"plc|PLC|Ltd\.?|Limited|N\.V\.|S\.A\.|AG|SE|Technologies|Platforms|& Co\.?))+$")

EXTRA_ALIASES = {
    "GOOGL": ["Google", "Alphabet", "YouTube"], "META": ["Meta", "Facebook", "Instagram"],
    "AMZN": ["Amazon", "AWS"], "MSFT": ["Microsoft"], "AAPL": ["Apple", "iPhone"],
    "NVDA": ["Nvidia", "NVIDIA"], "TSLA": ["Tesla"], "BRK-B": ["Berkshire"],
    "DIS": ["Disney"], "JPM": ["JPMorgan", "JP Morgan"], "KO": ["Coca-Cola"],
    "PEP": ["PepsiCo", "Pepsi"], "WMT": ["Walmart"], "XOM": ["Exxon", "ExxonMobil"],
    "CVX": ["Chevron"], "BA": ["Boeing"], "INTC": ["Intel"], "NFLX": ["Netflix"],
    "AVGO": ["Broadcom"], "LLY": ["Eli Lilly"], "UNH": ["UnitedHealth"],
    "GS": ["Goldman Sachs", "Goldman"], "MS": ["Morgan Stanley"], "BAC": ["Bank of America"],
    "MA": ["Mastercard"], "ORCL": ["Oracle"], "CRM": ["Salesforce"], "ADBE": ["Adobe"],
    "PLTR": ["Palantir"], "COST": ["Costco"], "MCD": ["McDonald's"], "NKE": ["Nike"],
    "PFE": ["Pfizer"], "MRK": ["Merck"], "QCOM": ["Qualcomm"], "MU": ["Micron"],
    "AMD": ["AMD"], "UBER": ["Uber"], "ABNB": ["Airbnb"], "PYPL": ["PayPal"],
}


def clean_name(name):
    name = re.sub(r"\s*\(.*?\)", "", str(name)).strip()
    name = re.sub(r"^The\s+", "", name)
    prev = None
    while prev != name:
        prev = name
        name = _SUFFIX.sub("", name).strip()
    return name


def build_matcher(universe):
    alias = {}
    tickers = set(universe["ticker"])
    for t, names in EXTRA_ALIASES.items():
        if t in tickers:
            for n in names:
                alias.setdefault(n, t)
    for _, r in universe.iterrows():
        n = clean_name(r["name"])
        if len(n) >= 3:
            alias.setdefault(n, r["ticker"])
    keys = sorted(alias, key=len, reverse=True)
    pattern = re.compile(r"(?<![\w-])(" + "|".join(re.escape(k) for k in keys) + r")(?![\w-])")
    return pattern, alias


MACRO = re.compile(
    r"\b(Fed|Federal Reserve|inflation|interest rate|rate cut|rate hike|tariff|Treasury|"
    r"recession|jobs report|payrolls|CPI|OPEC|oil price|sanction|export control|"
    r"Wall Street|S&P 500|Nasdaq|Dow)\b", re.I)


def tag_headlines(items, pattern, alias):
    for a in items:
        found = {alias[m] for m in pattern.findall(a["title"])}
        a["candidates"] = sorted(found)
        a["macro"] = bool(MACRO.search(a["title"]))
    return items
