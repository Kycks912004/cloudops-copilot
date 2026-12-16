"""Fidélité aux sources : un juge LLM vérifie que chaque affirmation de la réponse est appuyée
par les passages que le système a réellement récupérés.

Le juge est calibré sur 20 cas annotés à la main (data/judge_calibration.jsonl,
scripts/calibrate_judge.py). Il utilise un modèle différent de celui du système
(JUDGE_MODEL) pour limiter la complaisance d'un modèle envers ses propres réponses.
"""
from __future__ import annotations

import json
from functools import lru_cache

from . import config
from .llm import LLM, parse_json

JUDGE_PROMPT = """Tu es un vérificateur strict. On te donne des PASSAGES de documentation et une RÉPONSE.
Découpe la réponse en affirmations factuelles (chiffres, durées, noms, comportements, procédures).
Pour chacune, indique si elle est appuyée par les passages : appuyée = le passage dit la même chose,
éventuellement en d'autres mots ou dans une autre langue. Une affirmation plausible mais absente des passages
n'est PAS appuyée. Ignore les formules de politesse, les références [n] et les conseils génériques sans contenu factuel.

Réponds uniquement en JSON :
{"affirmations": [{"texte": "...", "appuyee": true}], "fidele": true}
« fidele » vaut true seulement si toutes les affirmations factuelles sont appuyées."""


def judge_llm() -> LLM:
    return LLM(base_url=config.JUDGE_BASE_URL, api_key=config.JUDGE_API_KEY or config.LLM_API_KEY,
               model=config.JUDGE_MODEL, temperature=0)


def judge(question: str, passages: list[str], answer: str, llm: LLM | None = None) -> dict:
    """Retourne {"fidele": bool, "affirmations": [...], "taux": float, "tokens": int}."""
    llm = llm or judge_llm()
    ctx = "\n\n".join(f"[{i + 1}] {p}" for i, p in enumerate(passages)) or "(aucun passage)"
    msgs = [{"role": "system", "content": JUDGE_PROMPT},
            {"role": "user", "content": f"QUESTION : {question}\n\nPASSAGES :\n{ctx}\n\nRÉPONSE :\n{answer}"}]
    resp = llm.chat(msgs, json_mode=True)
    data = parse_json(resp["message"].get("content") or "{}")
    claims = data.get("affirmations") or []
    ok = sum(1 for c in claims if c.get("appuyee"))
    return {"fidele": bool(data.get("fidele")) and ok == len(claims),
            "affirmations": claims,
            "taux": ok / len(claims) if claims else 1.0,
            "tokens": resp["usage"]["prompt"] + resp["usage"]["completion"]}


# ---------------------------------------------------------------------- passages réellement vus

@lru_cache(maxsize=1)
def _chunks_by_section() -> dict:
    out: dict = {}
    with open(config.INDEX_DIR / "chunks.jsonl", encoding="utf-8") as fh:
        for line in fh:
            c = json.loads(line)
            out.setdefault((c["url"], c["section"]), []).append(c["text"])
    return out


@lru_cache(maxsize=1)
def _traces_by_run() -> dict:
    out = {}
    if config.TRACES_DIR.exists():
        for path in sorted(config.TRACES_DIR.glob("*.jsonl")):
            for line in open(path, encoding="utf-8"):
                if line.strip():
                    d = json.loads(line)
                    out[d["run_id"]] = d["trace"]
    return out


@lru_cache(maxsize=1)
def _retriever():
    from .retriever import Retriever
    return Retriever()


def passages_for_run(run_id: str, max_passages: int = 12) -> list[str]:
    """Passages que le modèle a eus sous les yeux : morceaux récupérés (niveau 1) ou
    extraits renvoyés par l'outil search_docs (niveaux 2 et 3)."""
    trace = _traces_by_run().get(run_id) or []
    chunks = _chunks_by_section()
    seen, out = set(), []
    for ev in trace:
        if ev.get("type") == "retrieval":
            for h in ev.get("hits", []):
                key = (h["url"], h.get("section"))
                if key not in seen:
                    seen.add(key)
                    out += [f"{h['url']} · {h.get('section')} : {t}" for t in chunks.get(key, [])[:2]]
        elif ev.get("type") == "tool_call" and ev.get("tool") == "search_docs":
            # la trace raccourcit les résultats d'outils : on rejoue la recherche (déterministe)
            # pour retrouver exactement les extraits que le modèle a reçus
            for h in _retriever().search(ev.get("args", {}).get("query", "")):
                key = (h["url"], h.get("section"))
                if key not in seen:
                    seen.add(key)
                    out.append(f"{h['url']} · {h.get('section')} : {h['text'][:900]}")
    return out[:max_passages]
