import os
import sqlite3

from core.config import BASE_DIR

DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "bursa.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices(
    ticker TEXT, date TEXT, open REAL, close REAL, volume REAL,
    PRIMARY KEY(ticker, date));
CREATE TABLE IF NOT EXISTS news(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT, title TEXT, url TEXT, source TEXT, seen TEXT,
    tickers TEXT, sentiment REAL, impact REAL, horizon TEXT, rezumat TEXT,
    UNIQUE(run_date, url));
CREATE TABLE IF NOT EXISTS picks(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT, player TEXT, ticker TEXT, coins_in REAL,
    p_up_day REAL, p_up_week REAL, p_up_month REAL, motiv TEXT,
    trade_date TEXT, open_px REAL, close_px REAL, coins_out REAL,
    settled INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS predictions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT, ticker TEXT, horizon TEXT, days INTEGER, p_up REAL,
    ref_close REAL, target_date TEXT, target_close REAL, outcome INTEGER);
CREATE TABLE IF NOT EXISTS gemini_reports(
    run_date TEXT PRIMARY KEY, model TEXT, piata TEXT, stiri TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS runs(
    run_date TEXT PRIMARY KEY, started TEXT, finished TEXT,
    status TEXT, log TEXT);
"""


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = [r[1] for r in con.execute("PRAGMA table_info(predictions)")]
    if "player" not in cols:  # migrare v1 -> v2
        con.execute("ALTER TABLE predictions ADD COLUMN player TEXT DEFAULT 'llm'")
        con.execute("UPDATE predictions SET player='llm' WHERE player IS NULL")
        con.commit()
    return con
