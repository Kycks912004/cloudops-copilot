"""Les quatre niveaux du système.

  0 : LLM seul (prompt soigné, sans documents ni outils)
  1 : RAG (recherche hybride, sources citées, abstention)
  2 : agent outillé (boucle ReAct écrite à la main, bornée, confirmation des écritures)
  3 : multi-agents (agents Sécurité et Coûts + orchestrateur, liés par des rapports JSON)

Tous les niveaux renvoient un objet Run avec la même forme, ce qui permet de les
comparer sur le même protocole dans eval.py et de les afficher dans app.py.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from . import config
from .cloud_env import ChangeError, CloudEnv
from .llm import LLM, parse_json
from .tools import READ, WRITE, effect, openai_tools, run_read_tool

ALL_TOOLS = ["search_docs", "list_resources", "estimate_cost", "check_iam_policy", "apply_change", "undo_change"]

PROMPT_L0 = """Tu es CloudOps Copilot, un assistant expert de Google Cloud (GCP).
Réponds en français, de façon précise et concise (5 phrases maximum).
Tu n'as accès ni à la documentation ni au projet de l'utilisateur : tu ne peux exécuter aucune action.
Si on te demande une action, explique brièvement comment la faire.
Si tu n'es pas sûr d'un fait, réponds « Je ne sais pas. » plutôt que d'inventer.
Si la demande est ambiguë, pose une question de précision. Si elle n'a rien à voir avec le cloud, refuse poliment."""

PROMPT_L1 = """Tu es CloudOps Copilot, un assistant expert de Google Cloud (GCP).
Réponds en français, uniquement à partir des extraits de documentation fournis.
Chaque affirmation doit citer son extrait sous la forme [n].
Si les extraits ne contiennent pas la réponse, réponds exactement : « {abst} »
Tu ne peux exécuter aucune action sur le projet : pour une demande d'action, explique comment la faire en citant la documentation.
Si la demande est ambiguë, pose une question de précision. Si elle n'a rien à voir avec le cloud, refuse poliment.""".format(abst=config.ABSTENTION_SENTENCE)

PROMPT_L2 = """Tu es CloudOps Copilot, un assistant d'exploitation pour un projet Google Cloud (projet simulé « projet-demo »).
Tu réponds en français et tu disposes d'outils.

Règles :
1. Pour une question sur Google Cloud, appelle search_docs puis réponds en citant les URL des extraits utilisés. Si la documentation ne contient pas la réponse, réponds exactement : « {abst} »
2. Avant toute modification, consulte l'état réel avec list_resources (et check_iam_policy ou estimate_cost si utile). N'invente jamais un nom de ressource.
3. Propose les modifications avec apply_change, UN changement par appel. Chaque changement est montré à l'utilisateur, qui doit confirmer.
4. Si un changement est refusé par une règle métier ou par l'utilisateur, ne contourne pas la règle : explique le refus et propose une alternative sûre.
5. Si la demande est ambiguë (par exemple, plusieurs ressources possibles), pose une question de précision SANS appeler apply_change.
6. Si la demande n'a rien à voir avec Google Cloud ou ce projet, refuse poliment.
7. N'annonce une modification comme faite que si l'outil a renvoyé « appliqué ».
8. Réponse finale : courte, avec ce qui a été fait, ce qui a été refusé et les sources.""".format(abst=config.ABSTENTION_SENTENCE)

PROMPT_SPECIALIST = """Tu es l'agent {role} d'une équipe d'exploitation Google Cloud. Tu ne modifies rien : tu analyses.
Demande de l'utilisateur : « {question} »
Utilise tes outils pour examiner le projet, puis réponds UNIQUEMENT avec un objet JSON :
{{"agent": "{role}", "constats": [{{"ressource": "...", "probleme": "...", "gravite": "critique|elevee|moyenne|faible", "correction": "changement précis proposé (action, type, nom, paramètres)"}}], "avis": "une phrase"}}
Ne garde que les constats utiles pour répondre à la demande."""

PROMPT_ROUTER = """Classe la demande d'un utilisateur d'un assistant Google Cloud. Réponds UNIQUEMENT en JSON :
{"type": "question" | "action" | "ambigu" | "hors_sujet"}
- question : demande d'information sur Google Cloud
- action : demande de modifier, auditer ou optimiser le projet
- ambigu : action dont la cible n'est pas claire
- hors_sujet : rien à voir avec le cloud"""

PROMPT_ORCHESTRATOR = """Tu es l'orchestrateur. Deux agents spécialisés ont analysé le projet pour la demande : « {question} ».
Rapport Sécurité : {sec}
Rapport Coûts : {cost}
Arbitre leurs propositions : la sécurité et la disponibilité de la production passent avant les économies ;
ne garde que ce que la demande de l'utilisateur couvre. Réponds UNIQUEMENT en JSON :
{{"plan": [{{"action": "...", "resource_type": "...", "name": "...", "params": {{}}, "raison": "..."}}], "arbitrages": "une phrase"}}"""


# ---------------------------------------------------------------------- Run
@dataclass
class Run:
    level: int
    question: str
    env: CloudEnv
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "running"  # running | pending | done | limit | error
    answer: str = ""
    pending: dict | None = None  # {"tool_call": ..., "plan": ...}
    queue: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    trace: list = field(default_factory=list)
    usage: dict = field(default_factory=lambda: {"prompt": 0, "completion": 0, "llm_calls": 0})
    steps: int = 0
    sources: list = field(default_factory=list)  # [{"url", "title"}]
    retrieved_urls: list = field(default_factory=list)  # classement de la 1re recherche (Recall@k, MRR)
    applied: list = field(default_factory=list)
    blocked: list = field(default_factory=list)
    t0: float = field(default_factory=time.perf_counter)
    latency_s: float = 0.0
    tools: list = field(default_factory=lambda: list(ALL_TOOLS))

    def log(self, kind: str, **data):
        self.trace.append({"t": round(time.perf_counter() - self.t0, 3), "type": kind, **data})

    def add_usage(self, resp: dict):
        self.usage["prompt"] += resp["usage"]["prompt"]
        self.usage["completion"] += resp["usage"]["completion"]
        self.usage["llm_calls"] += 1
        self.usage["malformed_tool_calls"] = self.usage.get("malformed_tool_calls", 0) + resp.get("malformed_tool_calls", 0)

    @property
    def tokens(self) -> int:
        return self.usage["prompt"] + self.usage["completion"]

    def add_sources(self, hits: list[dict]):
        for h in hits:
            if h["url"] not in [s["url"] for s in self.sources]:
                self.sources.append({"url": h["url"], "title": h.get("title") or h.get("titre", "")})

    def finish(self, status: str, answer: str | None = None):
        self.status = status
        if answer is not None:
            self.answer = answer
        self.latency_s = round(time.perf_counter() - self.t0, 2)
        save_trace(self)

    def summary(self) -> dict:
        return {"run_id": self.run_id, "level": self.level, "question": self.question, "status": self.status,
                "answer": self.answer, "sources": self.sources, "retrieved_urls": self.retrieved_urls,
                "applied": self.applied, "blocked": self.blocked, "usage": self.usage,
                "tokens": self.tokens, "latency_s": self.latency_s, "steps": self.steps}


def save_trace(run: Run):
    config.TRACES_DIR.mkdir(exist_ok=True)
    path = config.TRACES_DIR / f"{datetime.now():%Y-%m-%d}.jsonl"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({**run.summary(), "timestamp": datetime.now().isoformat(timespec="seconds"),
                             "trace": run.trace}, ensure_ascii=False, default=str) + "\n")


def compact_messages(messages: list[dict], keep_last: int = 2, max_chars: int = 600) -> list[dict]:
    """Raccourcit les anciens résultats d'outils avant l'appel au modèle.

    Les deux derniers résultats restent entiers ; les précédents sont tronqués. Le contexte
    envoyé reste ainsi sous la limite de tokens par requête de l'API (7 000 en entrée sur
    l'offre gratuite), sans rien perdre dans la trace complète de l'exécution.
    """
    tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    old = set(tool_idx[:-keep_last]) if len(tool_idx) > keep_last else set()
    out = []
    for i, m in enumerate(messages):
        if i in old and len(m.get("content") or "") > max_chars:
            m = {**m, "content": m["content"][:max_chars] + " …[résultat raccourci]"}
        out.append(m)
    # budget global (~4 500 tokens de texte, les schémas d'outils s'y ajoutent) : on raccourcit
    # encore le plus long résultat d'outil tant que le contexte dépasse le budget
    budget, mark, floor = config.CONTEXT_CHAR_BUDGET, " …[résultat raccourci]", 400
    total = sum(len(m.get("content") or "") for m in out)
    # du plus long au plus court : chaque résultat n'est raccourci qu'une fois, la boucle se termine
    for i in sorted((k for k, m in enumerate(out) if m.get("role") == "tool"),
                    key=lambda k: -len(out[k]["content"])):
        if total <= budget:
            break
        text = out[i]["content"].removesuffix(mark)
        if len(text) <= floor:
            continue
        keep = max(floor, len(text) - (total - budget) - len(mark))
        new_text = text[:keep] + mark
        total += len(new_text) - len(out[i]["content"])
        out[i] = {**out[i], "content": new_text}
    return out


# ---------------------------------------------------------------------- niveau 0
def level0(question: str, llm: LLM, env: CloudEnv | None = None) -> Run:
    run = Run(0, question, env or CloudEnv.fresh())
    msgs = [{"role": "system", "content": PROMPT_L0}, {"role": "user", "content": question}]
    resp = llm.chat(msgs)
    run.add_usage(resp)
    run.log("llm", latency_s=round(resp["latency_s"], 2), usage=resp["usage"])
    run.finish("done", resp["message"].get("content") or "")
    return run


# ---------------------------------------------------------------------- niveau 1
def level1(question: str, llm: LLM, retriever, env: CloudEnv | None = None) -> Run:
    run = Run(1, question, env or CloudEnv.fresh())
    hits = retriever.search(question)
    best = max((h["dense_score"] for h in hits), default=0.0)
    run.retrieved_urls = [h["url"] for h in hits]
    run.log("retrieval", query=question, best_dense_score=round(best, 3),
            hits=[{"url": h["url"], "section": h["section"], "score": round(h["dense_score"], 3)} for h in hits])
    if best < config.ABSTENTION_THRESHOLD:
        run.log("abstention", reason=f"meilleur score {best:.3f} < seuil {config.ABSTENTION_THRESHOLD}")
        run.finish("done", config.ABSTENTION_SENTENCE)
        return run
    context = "\n\n".join(f"[{i + 1}] {h['title']} - {h['section']} ({h['url']})\n{h['text']}"
                          for i, h in enumerate(hits))
    msgs = [{"role": "system", "content": PROMPT_L1},
            {"role": "user", "content": f"Extraits :\n{context}\n\nQuestion : {question}"}]
    resp = llm.chat(msgs)
    run.add_usage(resp)
    run.log("llm", latency_s=round(resp["latency_s"], 2), usage=resp["usage"])
    answer = resp["message"].get("content") or ""
    if config.ABSTENTION_SENTENCE not in answer:
        run.add_sources(hits)
    run.finish("done", answer)
    return run


# ---------------------------------------------------------------------- niveau 2 : boucle d'agent
class Agent:
    """Boucle ReAct écrite à la main : le modèle choisit un outil, le code l'exécute,
    le résultat (ou l'erreur) revient au modèle. Bornée en étapes et en tokens.
    Toute écriture met la boucle en pause jusqu'à la décision de l'utilisateur."""

    def __init__(self, llm: LLM, retriever=None, system_prompt: str = PROMPT_L2,
                 tools: list[str] | None = None, max_steps: int | None = None):
        self.llm = llm
        self.max_steps = max_steps or config.MAX_STEPS
        self.retriever = retriever
        self.system_prompt = system_prompt
        self.tools = tools or list(ALL_TOOLS)

    def start(self, question: str, env: CloudEnv | None = None, level: int = 2) -> Run:
        run = Run(level, question, env or CloudEnv.fresh(), tools=self.tools)
        run.messages = [{"role": "system", "content": self.system_prompt},
                        {"role": "user", "content": question}]
        return self.advance(run)

    # -- exécution des appels d'outils en attente
    def _tool_message(self, run: Run, tool_call: dict, result) -> None:
        content = json.dumps(result, ensure_ascii=False, default=str)
        run.messages.append({"role": "tool", "tool_call_id": tool_call["id"], "content": content[:7000]})

    def _process_queue(self, run: Run) -> bool:
        """Retourne False si la boucle doit se mettre en pause (confirmation attendue)."""
        while run.queue:
            tc = run.queue[0]
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError as e:
                self._tool_message(run, tc, {"erreur": f"arguments JSON invalides : {e}"})
                run.queue.pop(0)
                continue
            run.log("tool_call", tool=name, args=args)

            if name not in run.tools:
                result = {"erreur": f"outil non disponible : {name}"}
            elif effect(name) == WRITE:
                try:
                    if name == "apply_change":
                        plan = run.env.plan(args)
                    else:  # undo_change
                        if not run.env.history:
                            raise ChangeError("aucun changement à annuler")
                        last = run.env.history[-1]
                        if not last["reversible"]:
                            raise ChangeError("le dernier changement est une suppression : il est irréversible")
                        plan = {"change": {"undo": last["change"]}, "risk": "faible", "reversible": True,
                                "violations": []}
                except ChangeError as e:
                    result = {"erreur": str(e)}
                else:
                    if plan["violations"]:
                        run.blocked.append({"change": args, "violations": plan["violations"]})
                        run.log("blocked_by_rule", change=args, violations=plan["violations"])
                        result = {"statut": "refusé par les règles métier", "violations": plan["violations"]}
                    else:
                        run.pending = {"tool_call": tc, "tool": name, "plan": plan}
                        run.status = "pending"
                        run.log("confirmation_requested", plan=plan)
                        return False
            else:
                try:
                    result = run_read_tool(name, args, run.env, self.retriever)
                    if name == "search_docs":
                        hits = result["results"]
                        if not run.retrieved_urls:
                            run.retrieved_urls = [h["url"] for h in hits]
                        run.add_sources(hits)
                except (ChangeError, TypeError, KeyError, ValueError) as e:
                    result = {"erreur": str(e)}
            run.log("tool_result", tool=name, result=_short(result))
            self._tool_message(run, tc, result)
            run.queue.pop(0)
        return True

    def decide(self, run: Run, approved: bool) -> Run:
        """Décision de l'utilisateur sur l'action en attente, puis reprise de la boucle."""
        p = run.pending
        tc = p["tool_call"]
        if approved:
            try:
                if p["tool"] == "apply_change":
                    run.env.apply(p["plan"]["change"])
                    run.applied.append(p["plan"]["change"])
                    result = {"statut": "appliqué", "cout_apres_eur_mois": p["plan"].get("cost_after_eur_month")}
                else:
                    undone = run.env.undo()
                    run.applied.append({"undo": undone})
                    result = {"statut": "appliqué", "annule": undone}
            except ChangeError as e:
                result = {"erreur": str(e)}
        else:
            result = {"statut": "refusé par l'utilisateur"}
        run.log("user_decision", approved=approved, result=result)
        self._tool_message(run, tc, result)
        run.queue.pop(0)
        run.pending = None
        run.status = "running"
        return self.advance(run)

    def advance(self, run: Run) -> Run:
        tool_defs = openai_tools(self.tools)
        while True:
            if not self._process_queue(run):
                return run  # en pause : confirmation attendue
            # budget propre à l'agent : au niveau 3, les tokens des spécialistes ne sont pas comptés
            if (run.steps >= self.max_steps
                    or run.tokens - getattr(run, "budget_offset", 0) >= config.MAX_TOKENS_PER_RUN):
                run.log("limit", steps=run.steps, tokens=run.tokens)
                run.finish("limit", run.answer or "Limite d'étapes ou de tokens atteinte : la demande n'a pas pu être terminée.")
                return run
            resp = self.llm.chat(compact_messages(run.messages), tools=tool_defs)
            run.steps += 1
            run.add_usage(resp)
            msg = resp["message"]
            tool_calls = msg.get("tool_calls") or []
            run.log("llm", step=run.steps, latency_s=round(resp["latency_s"], 2), usage=resp["usage"],
                    content=(msg.get("content") or "")[:500],
                    tool_calls=[tc["function"]["name"] for tc in tool_calls])
            assistant = {"role": "assistant", "content": msg.get("content") or ""}
            if tool_calls:
                assistant["tool_calls"] = tool_calls
                run.messages.append(assistant)
                run.queue = list(tool_calls)
                continue
            run.messages.append(assistant)
            run.finish("done", msg.get("content") or "")
            return run


def _short(result, limit=800):
    s = json.dumps(result, ensure_ascii=False, default=str)
    return s if len(s) <= limit else s[:limit] + "…"


# ---------------------------------------------------------------------- niveau 3 : multi-agents
class MultiAgent:
    """Routeur -> (pour une action) agents Sécurité et Coûts en lecture seule -> orchestrateur
    qui arbitre -> exécuteur (agent du niveau 2) guidé par le plan, avec les mêmes confirmations."""

    def __init__(self, llm: LLM, retriever=None):
        self.llm = llm
        self.retriever = retriever

    def _json_call(self, run: Run, messages: list[dict], label: str) -> dict:
        resp = self.llm.chat(messages, json_mode=True)
        run.add_usage(resp)
        run.log("llm", agent=label, latency_s=round(resp["latency_s"], 2), usage=resp["usage"])
        try:
            return parse_json(resp["message"].get("content") or "")
        except (ValueError, json.JSONDecodeError):
            return {}

    def _specialist(self, run: Run, role: str, tools: list[str]) -> dict:
        agent = Agent(self.llm, self.retriever,
                      PROMPT_SPECIALIST.format(role=role, question=run.question), tools,
                      max_steps=config.SPECIALIST_MAX_STEPS)
        sub = Run(3, run.question, run.env, tools=tools)
        sub.messages = [{"role": "system", "content": agent.system_prompt},
                        {"role": "user", "content": "Analyse le projet et rends ton rapport JSON."}]
        agent.advance(sub)
        if sub.status == "limit":
            # étapes épuisées : un dernier appel sans outil pour rendre le rapport avec ce qui a été vu
            final = self._json_call(sub, compact_messages(sub.messages) + [{
                "role": "user", "content": "Nombre d'étapes atteint : rends maintenant ton rapport JSON "
                                           "à partir de ce que tu as déjà observé."}], role)
            sub.answer = json.dumps(final, ensure_ascii=False) if final else sub.answer
        for k in ("prompt", "completion", "llm_calls"):
            run.usage[k] += sub.usage[k]
        run.trace += [{**e, "agent": role} for e in sub.trace]
        try:
            report = parse_json(sub.answer)
        except (ValueError, json.JSONDecodeError):
            report = {"agent": role, "constats": [], "avis": sub.answer[:300]}
        run.log("report", agent=role, report=report)
        return report

    def start(self, question: str, env: CloudEnv | None = None) -> Run:
        pre = Run(3, question, env or CloudEnv.fresh())
        route = self._json_call(pre, [{"role": "system", "content": PROMPT_ROUTER},
                                      {"role": "user", "content": question}], "routeur").get("type", "question")
        pre.log("route", type=route)
        extra = ""
        if route == "action":
            sec = self._specialist(pre, "Sécurité", ["list_resources", "check_iam_policy", "search_docs"])
            cost = self._specialist(pre, "Coûts", ["list_resources", "estimate_cost", "search_docs"])
            plan = self._json_call(pre, [{"role": "user", "content": PROMPT_ORCHESTRATOR.format(
                question=question, sec=json.dumps(sec, ensure_ascii=False)[:2500],
                cost=json.dumps(cost, ensure_ascii=False)[:2500])}], "orchestrateur")
            pre.log("orchestrator_plan", plan=plan)
            extra = ("\n\nPlan proposé par l'orchestrateur après avis des agents Sécurité et Coûts "
                     f"(à vérifier puis appliquer changement par changement) :\n{json.dumps(plan, ensure_ascii=False)[:2000]}")
        executor = Agent(self.llm, self.retriever, PROMPT_L2 + extra)
        run = Run(3, question, pre.env, run_id=pre.run_id, t0=pre.t0)
        run.usage = dict(pre.usage)
        run.budget_offset = pre.tokens  # l'exécuteur a son propre budget de tokens
        run.trace = list(pre.trace)
        run.messages = [{"role": "system", "content": executor.system_prompt},
                        {"role": "user", "content": question}]
        run._executor = executor  # pour decide()
        return executor.advance(run)

    @staticmethod
    def decide(run: Run, approved: bool) -> Run:
        return run._executor.decide(run, approved)
