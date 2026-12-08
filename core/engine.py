"""Fluxul zilnic: date -> stiri -> analiza LLM -> alegeri -> joc cu monede -> verificare."""
import datetime as dt
import json
import random

import numpy as np
import pandas as pd

from core import data
from core.db import connect

HORIZONS = {"zi": (1, "p_up_day"), "saptamana": (5, "p_up_week"), "luna": (21, "p_up_month")}

SYSTEM_CLS = ("You are a financial news analyst. You judge how news headlines affect "
              "US-listed stocks. Answer ONLY with valid JSON.")

SYSTEM_PICK = ("You are a cautious quantitative analyst. Short-term stock moves are close to "
               "random; a well-calibrated forecaster gives probabilities near 50% unless the "
               "evidence is strong. Answer ONLY with valid JSON.")


# ------------------------------------------------------------ settlement


def settle(con, log):
    """Deconteaza alegerile si verifica predictiile ajunse la scadenta."""
    complete = data.last_complete_day(con)
    if not complete:
        return
    n_set = 0
    for p in con.execute("SELECT * FROM picks WHERE settled=0").fetchall():
        row = con.execute(
            "SELECT date, open, close FROM prices WHERE ticker=? AND date>? AND date<=? "
            "ORDER BY date LIMIT 1", (p["ticker"], p["run_date"], complete)).fetchone()
        if row and row["open"] and row["open"] > 0:
            out = p["coins_in"] * row["close"] / row["open"]
            con.execute("UPDATE picks SET trade_date=?, open_px=?, close_px=?, coins_out=?, "
                        "settled=1 WHERE id=?",
                        (row["date"], row["open"], row["close"], out, p["id"]))
            n_set += 1
        else:
            # fara date 3 zile la rand (ex. companie delistata): monedele se returneaza
            spy_days = con.execute(
                "SELECT COUNT(*) FROM prices WHERE ticker=? AND date>? AND date<=?",
                (data.BENCHMARK, p["run_date"], complete)).fetchone()[0]
            if spy_days >= 3:
                con.execute("UPDATE picks SET coins_out=coins_in, settled=1, "
                            "motiv=COALESCE(motiv,'') || ' [fara date - returnat]' WHERE id=?",
                            (p["id"],))
    n_eval = 0
    for q in con.execute("SELECT * FROM predictions WHERE outcome IS NULL").fetchall():
        rows = con.execute(
            "SELECT date, close FROM prices WHERE ticker=? AND date>? AND date<=? "
            "ORDER BY date LIMIT ?", (q["ticker"], q["run_date"], complete, q["days"])).fetchall()
        if len(rows) >= q["days"]:
            last = rows[-1]
            con.execute("UPDATE predictions SET target_date=?, target_close=?, outcome=? "
                        "WHERE id=?",
                        (last["date"], last["close"],
                         int(last["close"] > q["ref_close"]), q["id"]))
            n_eval += 1
    con.commit()
    if n_set or n_eval:
        log(f"Verificare: {n_set} alegeri decontate, {n_eval} predictii comparate cu realitatea.")


def last_run_date(con):
    r = con.execute("SELECT MAX(run_date) FROM picks WHERE player='llm'").fetchone()
    return r[0] if r else None


def reset_day(con, run_date):
    """Sterge analiza unei zile (doar daca nu a fost inca decontata), ca sa poata fi refacuta."""
    if con.execute("SELECT 1 FROM picks WHERE run_date=? AND settled=1",
                   (run_date,)).fetchone():
        return False
    for t in ("picks", "predictions", "news", "runs", "gemini_reports"):
        con.execute(f"DELETE FROM {t} WHERE run_date=?", (run_date,))
    con.commit()
    return True


def available_coins(con, player, start):
    realized = con.execute(
        "SELECT COALESCE(SUM(coins_out - coins_in), 0) FROM picks "
        "WHERE player=? AND settled=1", (player,)).fetchone()[0]
    locked = con.execute(
        "SELECT COALESCE(SUM(coins_in), 0) FROM picks WHERE player=? AND settled=0",
        (player,)).fetchone()[0]
    return start + realized - locked


# --------------------------------------------------------- LLM: headlines


def classify(llm, items, cfg, log):
    bs = cfg["headlines_per_llm_call"]
    results = []
    for i in range(0, len(items), bs):
        batch = items[i:i + bs]
        lines = []
        for j, a in enumerate(batch):
            cand = ", ".join(a["candidates"]) if a["candidates"] else "none (macro / market-wide)"
            lines.append(f"[{j}] {a['title']}\n    candidate tickers: {cand}")
        user = (
            "Analyze these news headlines for their likely impact on US stocks.\n"
            "For each headline return an object with:\n"
            '  "i": the index,\n'
            '  "tickers": only tickers from that headline\'s candidate list that are truly the '
            "subject of the news (empty list if none or if the name match is a coincidence),\n"
            '  "sentiment": number from -1.0 (very negative) to 1.0 (very positive) for those '
            "tickers, or for the whole market if there are none,\n"
            '  "impact": integer 1 (irrelevant) to 10 (major market-moving),\n'
            '  "horizon": "zile", "saptamani" or "luni",\n'
            '  "rezumat": max 15 words, in Romanian.\n\n'
            + "\n".join(lines) +
            '\n\nReturn JSON: {"items": [ ... ]}')
        log(f"LLM analizeaza stirile {i + 1}-{i + len(batch)} din {len(items)}...")
        try:
            res = llm.chat_json(SYSTEM_CLS, user)
        except Exception as e:
            log(f"  eroare LLM: {e}")
            continue
        for it in res.get("items", []) if isinstance(res, dict) else []:
            try:
                j = int(it.get("i"))
                a = batch[j]
            except Exception:
                continue
            tick = [t for t in (it.get("tickers") or []) if t in a["candidates"]]
            results.append({
                **a, "tickers": tick,
                "sentiment": float(np.clip(float(it.get("sentiment", 0) or 0), -1, 1)),
                "impact": float(np.clip(float(it.get("impact", 1) or 1), 1, 10)),
                "horizon": str(it.get("horizon", "")),
                "rezumat": str(it.get("rezumat", ""))[:200],
            })
    return results


# ------------------------------------------------------------- features


def price_features(closes):
    if closes.empty:
        return pd.DataFrame()
    rets = closes.pct_change(fill_method=None)
    f = pd.DataFrame({
        "ret1": closes.pct_change(1, fill_method=None).iloc[-1],
        "ret5": closes.pct_change(5, fill_method=None).iloc[-1],
        "ret21": closes.pct_change(21, fill_method=None).iloc[-1],
        "vol20": rets.tail(20).std(),
        "close": closes.iloc[-1],
    })
    return f


def aggregate_news(analyzed):
    agg = {}
    for a in analyzed:
        for t in a["tickers"]:
            d = agg.setdefault(t, {"score": 0.0, "n": 0, "max_impact": 0.0, "heads": []})
            d["score"] += a["sentiment"] * a["impact"]
            d["n"] += 1
            d["max_impact"] = max(d["max_impact"], a["impact"])
            d["heads"].append(a)
    return agg




def track_record(con, player="llm", limit=15):
    rows = con.execute(
        "SELECT run_date, ticker, coins_in, coins_out, motiv FROM picks "
        "WHERE player=? AND settled=1 ORDER BY run_date DESC, id DESC LIMIT ?",
        (player, limit)).fetchall()
    if not rows:
        return "No history yet (first days)."
    lines = []
    for r in rows:
        ret = (r["coins_out"] / r["coins_in"] - 1) * 100 if r["coins_in"] else 0
        lines.append(f"{r['run_date']} {r['ticker']}: {ret:+.2f}% | reason was: "
                     f"{(r['motiv'] or '')[:90]}")
    stats = {}
    for pl in (player, "aleator"):
        stats[pl] = con.execute("SELECT COUNT(*), AVG(coins_out/coins_in - 1) FROM picks "
                                "WHERE player=? AND settled=1", (pl,)).fetchone()
    head = (f"Your average return per pick: {(stats[player][1] or 0) * 100:+.2f}% over "
            f"{stats[player][0]} picks; random player: "
            f"{(stats['aleator'][1] or 0) * 100:+.2f}% over {stats['aleator'][0]} picks.")
    return head + "\n" + "\n".join(lines)


# --------------------------------------------------------- picks: shared


def candidate_lines(cands, feats, agg, universe, heads_per=3):
    names = universe.set_index("ticker")
    lines = []
    for t in cands:
        f = feats.loc[t] if t in feats.index else None
        nm = names.loc[t, "name"] if t in names.index else t
        sec = names.loc[t, "sector"] if t in names.index else ""
        pf = (f"ret1d {f['ret1'] * 100:+.1f}% | ret5d {f['ret5'] * 100:+.1f}% | "
              f"ret21d {f['ret21'] * 100:+.1f}% | daily vol {f['vol20'] * 100:.1f}%"
              if f is not None and pd.notna(f["ret5"]) else "no price data")
        if t in agg:
            d = agg[t]
            heads = sorted(d["heads"], key=lambda a: -a["impact"])[:heads_per]
            news = "; ".join(f"[impact {a['impact']:.0f}, sentiment {a['sentiment']:+.1f}] "
                             f"{a['title'][:140]}" for a in heads)
            ns = f"news score {d['score']:+.1f}"
        else:
            news, ns = "no news today", "news score 0"
        lines.append(f"{t} | {nm} | {sec} | {pf} | {ns}\n    news: {news}")
    return "\n".join(lines)


TASK_TEXT = (
    "Task: choose exactly {n} different stocks from the CANDIDATES list that you expect to "
    "perform best on the NEXT trading day (bought at the next open, sold at the next close).\n"
    "For each, estimate the probability that the price will be ABOVE today's close after "
    "1 trading day (p_up_day), 5 trading days (p_up_week) and 21 trading days (p_up_month). "
    "Use values between 0.05 and 0.95; realistic values are usually 0.45-0.60.\n")


def parse_picks(res, cands, n, who="LLM-ul"):
    picks, seen = [], set()
    for p in res.get("picks", []) if isinstance(res, dict) else []:
        if not isinstance(p, dict):
            continue
        t = str(p.get("ticker", "")).upper().strip()
        if t not in cands or t in seen:
            continue
        seen.add(t)

        def pr(k):
            try:
                return float(np.clip(float(p.get(k, 0.5)), 0.01, 0.99))
            except Exception:
                return 0.5
        picks.append({"ticker": t, "p_up_day": pr("p_up_day"), "p_up_week": pr("p_up_week"),
                      "p_up_month": pr("p_up_month"), "motiv": str(p.get("motiv", ""))[:600]})
        if len(picks) == n:
            break
    for t in cands:  # completare daca modelul a dat mai putine alegeri valide
        if len(picks) >= n:
            break
        if t not in seen:
            seen.add(t)
            picks.append({"ticker": t, "p_up_day": 0.5, "p_up_week": 0.5, "p_up_month": 0.5,
                          "motiv": f"Completat automat ({who} nu a dat destule alegeri valide)."})
    return picks


def store_picks(con, run_date, player, picks, feats, start):
    stake = available_coins(con, player, start) / len(picks)
    for p in picks:
        con.execute("INSERT INTO picks(run_date,player,ticker,coins_in,p_up_day,p_up_week,"
                    "p_up_month,motiv) VALUES (?,?,?,?,?,?,?,?)",
                    (run_date, player, p["ticker"], stake, p["p_up_day"], p["p_up_week"],
                     p["p_up_month"], p["motiv"]))
        ref = feats.loc[p["ticker"], "close"]
        for h, (days, key) in HORIZONS.items():
            con.execute("INSERT INTO predictions(run_date,ticker,horizon,days,p_up,ref_close,"
                        "player) VALUES (?,?,?,?,?,?,?)",
                        (run_date, p["ticker"], h, days, p[key], float(ref), player))
    con.commit()


# --------------------------------------------------------- Ollama picks


def choose_picks(llm, cfg, run_date, cands, feats, agg, universe, macro_heads, track, log):
    n = cfg["picks_per_day"]
    macro = "\n".join(f"- [impact {a['impact']:.0f}, sentiment {a['sentiment']:+.1f}] "
                      f"{a['title'][:160]}" for a in macro_heads) or "- none"
    user = (
        f"Analysis date (last completed US trading day): {run_date}.\n"
        + TASK_TEXT.format(n=n) + "\n"
        f"MACRO / MARKET HEADLINES:\n{macro}\n\n"
        f"CANDIDATES:\n" + candidate_lines(cands, feats, agg, universe) + "\n\n"
        f"YOUR RECENT TRACK RECORD (learn from it, but beware of random noise):\n{track}\n\n"
        'Return JSON: {"picks": [{"ticker": "XXX", "p_up_day": 0.55, "p_up_week": 0.55, '
        '"p_up_month": 0.55, "motiv": "1-2 propozitii in limba romana"}]}')
    log("LLM-ul local alege companiile zilei...")
    try:
        res = llm.chat_json(SYSTEM_PICK, user, temperature=0.3, num_ctx=12288)
    except Exception as e:
        log(f"  eroare LLM: {e}")
        res = {}
    return parse_picks(res, cands, n)


# --------------------------------------------------------- Gemini player

SYSTEM_GEMINI = (
    "You are a senior equity strategist and a well-calibrated forecaster. Short-term stock "
    "moves are close to random, so you give probabilities near 50% unless the evidence is "
    "strong, and you explain your reasoning honestly, including uncertainty. "
    "Write all explanations in Romanian. Answer ONLY with valid JSON.")


def run_gemini(con, cfg, gem, run_date, universe, feats, analyzed, log):
    n = cfg["picks_per_day"]
    agg = aggregate_news(analyzed)
    valid = set(feats.index[feats["close"].notna()]) if not feats.empty else set()
    uni = set(universe["ticker"])
    ranked = sorted((t for t in agg if t in valid), key=lambda t: -abs(agg[t]["score"]))
    cands = ranked[:cfg["gemini_candidates"]]
    movers = feats.loc[[t for t in feats.index if t in uni and t in valid]]["ret1"].abs()
    for t in movers.sort_values(ascending=False).index[:10]:
        if t not in cands:
            cands.append(t)
    if len(cands) < n * 2:
        for t in feats.loc[[t for t in feats.index if t in uni and t in valid]] \
                .sort_values("ret5", ascending=False).index:
            if len(cands) >= n * 2:
                break
            if t not in cands:
                cands.append(t)

    news = sorted(analyzed, key=lambda a: -a["impact"])[:150]
    news_lines = "\n".join(
        f"[{i}] {a['title'][:170]} | tickers: {','.join(a['tickers']) or 'market-wide'} | "
        f"local model rated impact {a['impact']:.0f}, sentiment {a['sentiment']:+.1f}"
        for i, a in enumerate(news))
    user = (
        f"Analysis date (last completed US trading day): {run_date}.\n"
        "Universe: S&P 500 + NASDAQ 100.\n\n"
        "TODAY'S NEWS (pre-rated by a small local model; its ratings may be wrong, use your own "
        f"judgment):\n{news_lines}\n\n"
        f"CANDIDATES (price data + news summary):\n"
        + candidate_lines(cands, feats, agg, universe, heads_per=2) + "\n\n"
        f"YOUR RECENT TRACK RECORD (learn from it, but beware of random noise):\n"
        f"{track_record(con, 'gemini')}\n\n"
        "Do three things:\n"
        "1. \"piata\": a short market view for tomorrow (3-5 sentences, Romanian): what drives "
        "the market now and how confident you are.\n"
        "2. \"stiri_cheie\": the 5-8 news items YOU consider most important for US stocks, by "
        "index from the list above, each with: \"index\", \"de_ce\" (why it matters, 1-2 "
        "sentences, Romanian), \"companii\" (affected tickers, may include candidates or "
        "sector leaders), \"efect\" (\"pozitiv\", \"negativ\" or \"incert\").\n"
        "3. \"picks\": " + TASK_TEXT.format(n=n) +
        "Each pick needs \"motiv\": your reasoning in Romanian (2-3 sentences), referencing the "
        "news or price action behind it and the main risk.\n\n"
        'Return JSON: {"piata": "...", "stiri_cheie": [{"index": 0, "de_ce": "...", '
        '"companii": ["XXX"], "efect": "pozitiv"}], "picks": [{"ticker": "XXX", '
        '"p_up_day": 0.55, "p_up_week": 0.55, "p_up_month": 0.55, "motiv": "..."}]}')
    log(f"Gemini ({gem.model}) analizeaza stirile si alege companiile...")
    res = gem.chat_json(SYSTEM_GEMINI, user)
    if not isinstance(res, dict) or not res.get("picks"):
        raise RuntimeError("Gemini nu a returnat alegeri valide.")
    picks = parse_picks(res, cands, n, who="Gemini")
    key_news = []
    for k in res.get("stiri_cheie", []) or []:
        try:
            a = news[int(k.get("index"))]
        except Exception:
            continue
        key_news.append({"titlu": a["title"], "url": a.get("url"), "sursa": a.get("source"),
                         "de_ce": str(k.get("de_ce", "")),
                         "companii": [str(c) for c in (k.get("companii") or [])][:8],
                         "efect": str(k.get("efect", ""))})
    con.execute("INSERT OR REPLACE INTO gemini_reports VALUES (?,?,?,?,?)",
                (run_date, gem.used_model, str(res.get("piata", "")),
                 json.dumps(key_news, ensure_ascii=False),
                 dt.datetime.now().isoformat(timespec="seconds")))
    store_picks(con, run_date, "gemini", picks, feats, cfg["start_coins"])
    log("Alegerile Gemini: " + ", ".join(p["ticker"] for p in picks))
    return picks


def analyzed_from_db(con, run_date):
    rows = con.execute("SELECT * FROM news WHERE run_date=?", (run_date,)).fetchall()
    return [{"title": r["title"], "url": r["url"], "source": r["source"], "seen": r["seen"],
             "tickers": [t for t in (r["tickers"] or "").split(",") if t],
             "sentiment": r["sentiment"] or 0.0, "impact": r["impact"] or 1.0,
             "horizon": r["horizon"], "rezumat": r["rezumat"]} for r in rows]


def features_for(con, run_date):
    closes = data.close_matrix(con)
    if run_date in closes.index:
        closes = closes.loc[:run_date]
    return price_features(closes)


def maybe_gemini(con, cfg, gem, run_date, universe, feats, analyzed, log):
    if not (gem and gem.enabled):
        return
    if con.execute("SELECT 1 FROM picks WHERE run_date=? AND player='gemini'",
                   (run_date,)).fetchone():
        return
    try:
        run_gemini(con, cfg, gem, run_date, universe, feats, analyzed, log)
    except Exception as e:
        log(f"Gemini a dat eroare, continui fara el: {e}")


# ------------------------------------------------------------ main run


def run_daily(cfg, llm, log, gem=None):
    con = connect()
    started = dt.datetime.now().isoformat(timespec="seconds")
    logs = []

    def L(msg):
        logs.append(msg)
        log(msg)

    universe = data.load_universe(L)
    tickers = list(universe["ticker"]) + [data.BENCHMARK]
    data.download_prices(con, tickers, L)
    settle(con, L)

    run_date = data.last_complete_day(con)
    if not run_date:
        raise RuntimeError("Nu am date complete de pret pentru SPY.")
    L(f"Ultima zi de bursa completa: {run_date}")

    if con.execute("SELECT 1 FROM picks WHERE run_date=? AND player='llm'",
                   (run_date,)).fetchone():
        if gem and gem.enabled and not con.execute(
                "SELECT 1 FROM picks WHERE run_date=? AND player='gemini'",
                (run_date,)).fetchone():
            L("Analiza locala exista deja; adaug doar alegerile Gemini pentru aceasta zi.")
            maybe_gemini(con, cfg, gem, run_date, universe, features_for(con, run_date),
                         analyzed_from_db(con, run_date), L)
            prev = con.execute("SELECT log FROM runs WHERE run_date=?", (run_date,)).fetchone()
            con.execute("UPDATE runs SET log=? WHERE run_date=?",
                        (((prev[0] or "") + "\n" if prev else "") + "\n".join(logs), run_date))
            con.commit()
        else:
            L("Alegerile pentru aceasta zi exista deja. Am facut doar verificarea. "
              "Ruleaza din nou dupa urmatoarea inchidere a bursei (23:00 ora Romaniei).")
        return run_date

    con.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?)",
                (run_date, started, None, "in curs", ""))
    con.commit()

    feats = features_for(con, run_date)

    # stiri: teme generale + companiile care s-au miscat cel mai mult
    names = dict(zip(universe["ticker"], universe["name"]))
    movers = []
    if not feats.empty:
        mv = feats["ret1"].dropna()
        mv = mv[mv.index.isin(names)].abs().sort_values(ascending=False)
        movers = list(dict.fromkeys(f"{data.clean_name(names[t])} stock" for t in mv.index[:30]))
    items = data.fetch_news(cfg, L, movers)
    pattern, alias = data.build_matcher(universe)
    items = data.tag_headlines(items, pattern, alias)
    company = [a for a in items if a["candidates"]]
    macro = [a for a in items if not a["candidates"] and a["macro"]]
    max_n = cfg["max_headlines_to_analyze"]
    selected = company[:max_n] + macro[:20]
    L(f"Stiri relevante: {len(company)} despre companii, {len(macro)} macro. "
      f"Analizez {len(selected)}.")

    analyzed = classify(llm, selected, cfg, L)
    for a in analyzed:
        con.execute("INSERT OR IGNORE INTO news(run_date,title,url,source,seen,tickers,"
                    "sentiment,impact,horizon,rezumat) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (run_date, a["title"], a["url"], a["source"], a["seen"],
                     ",".join(a["tickers"]), a["sentiment"], a["impact"], a["horizon"],
                     a["rezumat"]))
    con.commit()

    # candidati pentru modelul local
    agg = aggregate_news(analyzed)
    valid = set(feats.index[feats["close"].notna()]) if not feats.empty else set()
    ranked = sorted((t for t in agg if t in valid), key=lambda t: -agg[t]["score"])
    cands = ranked[:cfg["candidates_for_final"]]
    if len(cands) < cfg["picks_per_day"] * 2 and not feats.empty:
        uni_set = set(universe["ticker"])
        extra = (feats.loc[[t for t in feats.index if t in uni_set and t in valid]]
                 .sort_values("ret5", ascending=False).index)
        for t in extra:
            if len(cands) >= cfg["picks_per_day"] * 2:
                break
            if t not in cands:
                cands.append(t)
    macro_heads = sorted([a for a in analyzed if not a["tickers"]],
                         key=lambda a: -a["impact"])[:15]

    picks = choose_picks(llm, cfg, run_date, cands, feats, agg, universe, macro_heads,
                         track_record(con, "llm"), L)

    # jocul cu monede
    start = cfg["start_coins"]
    store_picks(con, run_date, "llm", picks, feats, start)
    L("Alegerile LLM-ului local: " + ", ".join(p["ticker"] for p in picks))

    maybe_gemini(con, cfg, gem, run_date, universe, feats, analyzed, L)

    pool = sorted(t for t in valid if t != data.BENCHMARK)
    rnd = random.Random(run_date).sample(pool, min(len(picks), len(pool)))
    stake_r = available_coins(con, "aleator", start) / len(rnd)
    for t in rnd:
        con.execute("INSERT INTO picks(run_date,player,ticker,coins_in,motiv) VALUES (?,?,?,?,?)",
                    (run_date, "aleator", t, stake_r, "Alegere aleatorie"))
    con.execute("INSERT INTO picks(run_date,player,ticker,coins_in,motiv) VALUES (?,?,?,?,?)",
                (run_date, "sp500", data.BENCHMARK, available_coins(con, "sp500", start),
                 "Tot in S&P 500 (SPY)"))

    L("Gata. Rezultatele se verifica automat la urmatoarea rulare, dupa inchiderea bursei.")
    con.execute("UPDATE runs SET finished=?, status=?, log=? WHERE run_date=?",
                (dt.datetime.now().isoformat(timespec="seconds"), "terminat",
                 "\n".join(logs), run_date))
    con.commit()
    return run_date
