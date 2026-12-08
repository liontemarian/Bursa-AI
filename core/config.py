import json
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

DEFAULTS = {
    "ollama_url": "http://localhost:11434",
    "model": "qwen2.5:7b",
    "start_coins": 1000,
    "picks_per_day": 5,
    "max_headlines_to_analyze": 120,
    "headlines_per_llm_call": 8,
    "candidates_for_final": 25,
    "news_timespan": "1d",
    "finnhub_api_key": "",
    "gemini_api_key": "",
    "gemini_model": "gemini-3.8-flash",
    "gemini_candidates": 40,
}


def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg
