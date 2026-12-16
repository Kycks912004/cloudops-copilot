"""Client minimal pour toute API compatible OpenAI (Groq, OpenRouter, Ollama...).

Écrit avec `requests` uniquement : aucun framework d'agent.
"""
from __future__ import annotations

import json
import re
import time

import requests

from . import config


class LLMError(Exception):
    pass


class LLM:
    def __init__(self, base_url=None, api_key=None, model=None, temperature=None):
        self.base_url = (base_url or config.LLM_BASE_URL).rstrip("/")
        self.api_key = api_key or config.LLM_API_KEY
        self.model = model or config.LLM_MODEL
        self.temperature = config.LLM_TEMPERATURE if temperature is None else temperature

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             json_mode: bool = False, max_retries: int = 8) -> dict:
        """Retourne {"message": {...}, "usage": {"prompt": int, "completion": int}, "latency_s": float}."""
        body = {"model": self.model, "messages": messages, "temperature": self.temperature,
                "max_tokens": config.LLM_MAX_TOKENS}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        delay = 2.0
        malformed = 0  # appels d'outil mal formés rejetés par l'API (code tool_use_failed)
        shrunk = 0  # nombre de raccourcissements après une erreur 413
        last_error = ""
        attempt = -1
        while attempt + 1 < max_retries:  # les attentes de quota journalier ne comptent pas comme tentatives
            attempt += 1
            t0 = time.perf_counter()
            try:
                r = requests.post(f"{self.base_url}/chat/completions", headers=headers,
                                  data=json.dumps(body), timeout=config.LLM_TIMEOUT_S)
            except requests.RequestException as e:
                if attempt == max_retries - 1:
                    raise LLMError(f"API injoignable : {e}") from e
                time.sleep(delay)
                delay = min(delay * 2, 30)
                continue
            latency = time.perf_counter() - t0
            if r.status_code == 429 or r.status_code >= 500:  # quota ou erreur serveur : on réessaie
                last_error = f"{r.status_code} : {r.text[:300]}"
                if config.WAIT_FOR_DAILY_QUOTA and "per day" in r.text:
                    # quota journalier atteint : on attend le délai indiqué au lieu d'abandonner
                    m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m)?([\d.]+)s", r.text)
                    wait = (int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + float(m.group(3))) if m else 600
                    print(f"  quota journalier atteint : attente de {wait / 60:.0f} min", flush=True)
                    time.sleep(min(wait + 5, 3 * 3600))
                    attempt -= 1
                    continue
                wait = float(r.headers.get("retry-after", delay))
                time.sleep(min(wait, 60))
                delay = min(delay * 2, 30)
                continue
            if r.status_code == 413 and shrunk < 6:
                # requête au-dessus de la limite d'entrée de l'API gratuite : on retire l'excédent annoncé
                # (≈ 3 caractères par token, plus une marge) au plus long message, consigne système comprise
                m = re.search(r"Limit (\d+), Requested (\d+)", r.text)
                excess_chars = ((int(m.group(2)) - int(m.group(1))) * 3 + 1500) if m else 3000
                body["messages"] = msgs = [dict(x) for x in body["messages"]]
                cands = [i for i, x in enumerate(msgs) if len(x.get("content") or "") > 600]
                if cands:
                    i = max(cands, key=lambda k: len(msgs[k]["content"]))
                    c = msgs[i]["content"]
                    msgs[i]["content"] = c[: max(400, len(c) - excess_chars)] + " …[raccourci]"
                    shrunk += 1
                    print(f"  requête trop grande : message raccourci ({shrunk})", flush=True)
                    continue
            if r.status_code == 400 and "tool_use_failed" in r.text and malformed < 2:
                # le modèle a produit un appel d'outil invalide : on redemande, au plus deux fois
                malformed += 1
                body["temperature"] = max(self.temperature, 0.4)  # à température 0, la même erreur reviendrait
                continue
            if r.status_code != 200:
                raise LLMError(f"Erreur API {r.status_code} : {r.text[:500]}")
            data = r.json()
            usage = data.get("usage") or {}
            msg = data["choices"][0]["message"]
            return {
                "message": msg,
                "usage": {"prompt": usage.get("prompt_tokens", 0),
                          "completion": usage.get("completion_tokens", 0)},
                "latency_s": latency,
                "malformed_tool_calls": malformed,
            }
        raise LLMError(f"Trop de tentatives (dernière erreur {last_error})")


def parse_json(text: str) -> dict:
    """Extrait le premier objet JSON d'une réponse de modèle."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("pas de JSON dans la réponse")
    return json.loads(text[start:end + 1])
