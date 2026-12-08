import pandas as pd
import streamlit as st

from core import engine
from core.config import load_config
from core.db import connect
from core.llm import Gemini, Ollama

st.set_page_config(page_title="Bursa AI", page_icon="📈", layout="wide")
cfg = load_config()
llm = Ollama(cfg["ollama_url"], cfg["model"])
gem = Gemini(cfg.get("gemini_api_key"), cfg.get("gemini_model"))
PLAYERS = {"llm": "LLM local", "gemini": "Gemini", "aleator": "Aleator", "sp500": "S&P 500"}

# ------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("📈 Bursa AI")
    ok, has_model, _ = llm.status()
    if ok and has_model:
        st.success(f"Ollama rulează · model {cfg['model']}")
    elif ok:
        st.warning(f"Ollama rulează, dar modelul {cfg['model']} nu e descărcat. "
                   f"Deschide un terminal și rulează: ollama pull {cfg['model']}")
    else:
        st.error("Ollama nu rulează. Pornește aplicația Ollama și reîncarcă pagina.")
    if gem.enabled:
        st.info(f"Gemini activ · {cfg['gemini_model']}")
    else:
        st.caption("Gemini inactiv (adaugă gemini_api_key în config.json).")
    run = st.button("▶ Pornește analiza", type="primary",
                    disabled=not (ok and has_model))
    st.caption("Rulează o dată pe zi, după închiderea bursei americane "
               "(după 23:00 ora României). Durează 5–20 de minute.")
    with st.expander("Avansat"):
        _c = connect()
        _last = engine.last_run_date(_c)
        st.caption("Șterge analiza ultimei zile (doar dacă nu a fost încă verificată) "
                   "și o reface de la zero.")
        redo = st.button(f"↻ Refă analiza din {_last}" if _last else "↻ Refă analiza",
                         disabled=not (_last and ok and has_model))
        if redo:
            if engine.reset_day(_c, _last):
                run = True
            else:
                st.error("Ziua a fost deja verificată cu realitatea; nu mai poate fi refăcută.")
    st.divider()
    st.caption("Experiment de cercetare. Nu e sfat de investiții. "
               "Monedele sunt virtuale.")

if run:
    with st.status("Analiză în curs...", expanded=True) as status:
        try:
            engine.run_daily(cfg, llm, st.write, gem)
            status.update(label="Analiză terminată", state="complete")
        except Exception as e:
            st.exception(e)
            status.update(label="Analiza s-a oprit cu o eroare", state="error")

con = connect()


def q(sql, params=()):
    return pd.read_sql_query(sql, con, params=params)


tab_azi, tab_gem, tab_monede, tab_stiri, tab_cal, tab_jurnal = st.tabs(
    ["Azi", "Gemini", "Monede", "Știri", "Calibrare", "Jurnal"])

# ---------------------------------------------------------------- azi
with tab_azi:
    dates = q("SELECT DISTINCT run_date FROM picks WHERE player='llm' ORDER BY run_date DESC")
    if dates.empty:
        st.info("Încă nu există nicio analiză. Apasă „Pornește analiza” din stânga.")
    else:
        d = st.selectbox("Ziua analizei", dates["run_date"], key="azi_d")
        st.caption("Alegerile se cumpără la deschiderea următoarei zile de bursă și se vând la "
                   "închiderea ei. Probabilitățile se referă la prețul de închidere al zilei "
                   "analizate.")
        for pl in ("llm", "gemini"):
            p = q("SELECT ticker, p_up_day, p_up_week, p_up_month, motiv, coins_in, coins_out, "
                  "settled FROM picks WHERE player=? AND run_date=?", (pl, d))
            if p.empty:
                continue
            st.subheader(PLAYERS[pl])
            for _, r in p.iterrows():
                with st.container(border=True):
                    c1, c2, c3, c4, c5 = st.columns([1.2, 1, 1, 1, 1.4])
                    c1.markdown(f"### {r['ticker']}")
                    c2.metric("Crește mâine", f"{r['p_up_day'] * 100:.0f}%")
                    c3.metric("Crește în 5 zile", f"{r['p_up_week'] * 100:.0f}%")
                    c4.metric("Crește în 21 de zile", f"{r['p_up_month'] * 100:.0f}%")
                    if r["settled"]:
                        ch = (r["coins_out"] / r["coins_in"] - 1) * 100
                        c5.metric("Rezultat", f"{r['coins_out'] - r['coins_in']:+.1f} monede",
                                  f"{ch:+.2f}%")
                    else:
                        c5.metric("Rezultat", "în așteptare")
                    st.write(r["motiv"])

# -------------------------------------------------------------- gemini
with tab_gem:
    import json as _json
    gr = q("SELECT * FROM gemini_reports ORDER BY run_date DESC")
    if gr.empty:
        st.info("Încă nu există niciun raport Gemini. "
                + ("Apasă „Pornește analiza”." if gem.enabled
                   else "Adaugă cheia gemini_api_key în config.json."))
    else:
        d = st.selectbox("Ziua", gr["run_date"], key="gem_d")
        r = gr[gr["run_date"] == d].iloc[0]
        st.caption(f"Model: {r['model']} · generat {r['created']}")
        st.subheader("Perspectiva asupra pieței")
        st.write(r["piata"])
        st.subheader("Știrile alese de Gemini")
        EF = {"pozitiv": "🟢", "negativ": "🔴", "incert": "🟡"}
        for k in _json.loads(r["stiri"] or "[]"):
            with st.container(border=True):
                st.markdown(f"{EF.get(k.get('efect'), '⚪')} **[{k['titlu']}]({k.get('url')})**"
                            + (f" · {k['sursa']}" if k.get("sursa") else ""))
                if k.get("companii"):
                    st.caption("Companii afectate: " + ", ".join(k["companii"]))
                st.write(k.get("de_ce", ""))
        st.subheader("Alegerile și raționamentul")
        p = q("SELECT ticker, p_up_day, p_up_week, p_up_month, motiv FROM picks "
              "WHERE player='gemini' AND run_date=?", (d,))
        for _, x in p.iterrows():
            st.markdown(f"**{x['ticker']}** · mâine {x['p_up_day'] * 100:.0f}% · "
                        f"5 zile {x['p_up_week'] * 100:.0f}% · "
                        f"21 zile {x['p_up_month'] * 100:.0f}%")
            st.write(x["motiv"])

# -------------------------------------------------------------- monede
with tab_monede:
    start = cfg["start_coins"]
    cols = st.columns(len(PLAYERS))
    for i, (k, label) in enumerate(PLAYERS.items()):
        bal = engine.available_coins(con, k, start) + (q(
            "SELECT COALESCE(SUM(coins_in),0) s FROM picks WHERE player=? AND settled=0",
            (k,))["s"].iloc[0])
        cols[i].metric(label, f"{bal:,.1f} monede", f"{(bal / start - 1) * 100:+.2f}%")
    s = q("SELECT player, trade_date, SUM(coins_out - coins_in) pnl FROM picks "
          "WHERE settled=1 AND trade_date IS NOT NULL GROUP BY player, trade_date")
    if s.empty:
        st.info("Graficul apare după prima zi decontată (a doua rulare).")
    else:
        pv = s.pivot(index="trade_date", columns="player", values="pnl").fillna(0).cumsum() + start
        pv = pv.rename(columns=PLAYERS)
        st.line_chart(pv)
        st.caption("Linia LLM trebuie să bată constant linia Aleator și S&P 500 timp de luni "
                   "de zile ca să însemne ceva. Câteva zile bune pot fi doar noroc.")
        det = q("SELECT run_date AS zi, player, ticker, coins_in, coins_out FROM picks "
                "WHERE settled=1 ORDER BY run_date DESC, player")
        det["randament %"] = (det["coins_out"] / det["coins_in"] - 1) * 100
        det["player"] = det["player"].map(PLAYERS)
        st.dataframe(det, hide_index=True)

# -------------------------------------------------------------- stiri
with tab_stiri:
    nd = q("SELECT DISTINCT run_date FROM news ORDER BY run_date DESC")
    if nd.empty:
        st.info("Nicio știre analizată încă.")
    else:
        d = st.selectbox("Ziua", nd["run_date"], key="stiri_d")
        n = q("SELECT impact, sentiment, tickers AS companii, rezumat, title AS titlu, "
              "source AS sursa, url FROM news WHERE run_date=? ORDER BY impact DESC", (d,))
        only = st.checkbox("Doar știrile cu impact ≥ 6")
        if only:
            n = n[n["impact"] >= 6]
        st.dataframe(n, hide_index=True,
                     column_config={"url": st.column_config.LinkColumn("link")})

# ----------------------------------------------------------- calibrare
with tab_cal:
    pr = q("SELECT COALESCE(player, 'llm') player, horizon, p_up, outcome FROM predictions "
           "WHERE outcome IS NOT NULL")
    if pr.empty:
        st.info("Calibrarea apare după ce predicțiile ajung la scadență: după o zi pentru "
                "„mâine”, 5 zile de bursă pentru „săptămână” și 21 pentru „lună”. "
                "Pentru concluzii solide ai nevoie de câteva sute de predicții.")
    else:
        rows = []
        for (pl, h) in [(pl, h) for pl in ("llm", "gemini") for h in ("zi", "saptamana", "luna")]:
            x = pr[(pr["horizon"] == h) & (pr["player"] == pl)]
            if x.empty:
                continue
            acc = ((x["p_up"] > 0.5) == (x["outcome"] == 1)).mean()
            brier = ((x["p_up"] - x["outcome"]) ** 2).mean()
            rows.append({"model": PLAYERS[pl], "orizont": h, "predicții": len(x), "acuratețe": f"{acc * 100:.1f}%",
                         "Brier (mai mic = mai bine, 0.25 = hazard)": round(brier, 4),
                         "a crescut de fapt": f"{x['outcome'].mean() * 100:.1f}%"})
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        bins = [0, 0.4, 0.45, 0.5, 0.55, 0.6, 1.0]
        pr["interval"] = pd.cut(pr["p_up"], bins, include_lowest=True).astype(str)
        cal = (pr.assign(model=pr["player"].map(PLAYERS))
               .groupby(["model", "interval"], observed=True)
               .agg(n=("outcome", "size"), estimat=("p_up", "mean"), real=("outcome", "mean"))
               .reset_index())
        st.subheader("Curba de calibrare (toate orizonturile)")
        st.caption("Pentru un model bine calibrat, coloana „real” e apropiată de „estimat”.")
        st.dataframe(cal, hide_index=True)
        for m in cal["model"].unique():
            st.caption(m)
            st.bar_chart(cal[cal["model"] == m].set_index("interval")[["estimat", "real"]])

# -------------------------------------------------------------- jurnal
with tab_jurnal:
    r = q("SELECT run_date, started, finished, status, log FROM runs ORDER BY run_date DESC")
    if r.empty:
        st.info("Nicio rulare încă.")
    for _, x in r.iterrows():
        with st.expander(f"{x['run_date']} · {x['status']} · pornit {x['started']}"):
            st.text(x["log"] or "")
