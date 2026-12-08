# Bursa AI — AI Stock Market Analysis

A local application that uses an LLM to **analyze global news and the US stock market** (S&P 500 + NASDAQ 100), estimate the probability of price moves, and test its own predictions in a virtual-coin game.

> Runs locally with [Ollama](https://ollama.com). For learning and experimentation only — **not financial advice**.

## How it works
Every evening after the US market closes:
1. Downloads prices for S&P 500 + NASDAQ 100 (Yahoo Finance).
2. Collects the day's world news (GDELT).
3. A local LLM scores each relevant headline: which companies it affects, sentiment and impact.
4. The LLM picks 5 companies for the next day and gives probabilities of growth over 1, 5 and 21 trading days.
5. **Virtual-coin game** — 1,000 coins invested in the picks, compared against a random player and the S&P 500 (SPY).
6. On the next run, predictions are checked against reality and the model receives its own track record to calibrate.

## Tech stack
Python · Streamlit dashboard · SQLite · pandas · yfinance · Ollama (qwen2.5) · optional Gemini

## Getting started
```bash
pip install -r requirements.txt
cp config.example.json config.json   # optional: add your own API keys
streamlit run app.py
```
On Windows you can use `instaleaza.bat` (one-time setup) and `porneste.bat`.

Detailed guide (Romanian): [CITESTE-MA.txt](CITESTE-MA.txt)
