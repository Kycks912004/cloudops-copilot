"""Point d'entrée commun aux quatre niveaux (utilisé par app.py et eval.py)."""
from __future__ import annotations

from .cloud_env import CloudEnv
from .levels import Agent, MultiAgent, Run, level0, level1
from .llm import LLM

LEVEL_NAMES = {0: "0 · LLM seul", 1: "1 · RAG", 2: "2 · Agent", 3: "3 · Multi-agents"}


class Copilot:
    def __init__(self, llm: LLM | None = None, retriever=None):
        self.llm = llm or LLM()
        self._retriever = retriever

    @property
    def retriever(self):
        if self._retriever is None:
            from .retriever import Retriever
            self._retriever = Retriever()
        return self._retriever

    def ask(self, level: int, question: str, env: CloudEnv | None = None) -> Run:
        env = env or CloudEnv.fresh()
        if level == 0:
            return level0(question, self.llm, env)
        if level == 1:
            return level1(question, self.llm, self.retriever, env)
        if level == 2:
            return Agent(self.llm, self.retriever).start(question, env)
        if level == 3:
            return MultiAgent(self.llm, self.retriever).start(question, env)
        raise ValueError("niveau inconnu")

    def decide(self, run: Run, approved: bool) -> Run:
        if run.level == 3:
            return MultiAgent.decide(run, approved)
        return Agent(self.llm, self.retriever).decide(run, approved)
