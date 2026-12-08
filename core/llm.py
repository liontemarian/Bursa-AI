"""Comunicarea cu Ollama (LLM local)."""
import json
import re

import requests


class Ollama:
    def __init__(self, url, model):
        self.url = url.rstrip("/")
        self.model = model

    def status(self):
        """Intoarce (ruleaza, modelul_e_descarcat, mesaj)."""
        try:
            r = requests.get(self.url + "/api/tags", timeout=3)
            names = [m.get("name", "") for m in r.json().get("models", [])]
        except Exception:
            return False, False, "Ollama nu ruleaza."
        base = self.model if ":" in self.model else self.model + ":latest"
        has = any(n == self.model or n == base for n in names)
        return True, has, ("Model pregatit." if has else "Modelul nu e descarcat.")

    def chat_json(self, system, user, temperature=0.2, num_ctx=8192):
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "format": "json",
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": num_ctx},
        }
        r = requests.post(self.url + "/api/chat", json=payload, timeout=900)
        r.raise_for_status()
        return parse_json(r.json()["message"]["content"])


class Gemini:
    """Gemini prin API-ul Google AI Studio (plan gratuit)."""
    BASE = "https://generativelanguage.googleapis.com/v1beta/models/"
    FALLBACKS = ["gemini-flash-latest", "gemini-3.6-flash", "gemini-3.5-flash-lite"]

    def __init__(self, api_key, model):
        self.key = (api_key or "").strip()
        self.model = model
        self.used_model = model

    @property
    def enabled(self):
        return bool(self.key)

    def _call(self, model, system, user, temperature):
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": temperature,
                                 "responseMimeType": "application/json"},
        }
        return requests.post(self.BASE + model + ":generateContent", json=body,
                             headers={"x-goog-api-key": self.key}, timeout=300)

    def chat_json(self, system, user, temperature=0.3):
        import time
        last = ""
        for model in [self.model] + [m for m in self.FALLBACKS if m != self.model]:
            for attempt in range(3):
                r = self._call(model, system, user, temperature)
                if r.status_code in (429, 500, 503):
                    last = f"{model}: HTTP {r.status_code} {r.text[:200]}"
                    time.sleep(15 * (attempt + 1))
                    continue
                if r.status_code == 404:
                    last = f"{model}: modelul nu exista"
                    break
                if r.status_code != 200:
                    raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:300]}")
                js = r.json()
                parts = (js.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                self.used_model = model
                return parse_json(text)
        raise RuntimeError(f"Gemini nu a raspuns. {last}")


def parse_json(text):
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {}
