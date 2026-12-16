"""Recherche hybride : dense (embeddings e5) + lexicale (BM25), fusionnées par Reciprocal Rank Fusion.

Pourquoi hybride : BM25 retrouve les termes exacts (roles/storage.objectViewer, e2-medium,
allUsers) ; le dense retrouve les reformulations et fait le pont français -> anglais.
"""
from __future__ import annotations

import json
import re

import numpy as np

from . import config

_TOKEN = re.compile(r"[a-zA-Z0-9_./-]+")
_model = None


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        try:  # modèle déjà en cache : pas d'appel réseau (évite les blocages si la connexion est instable)
            _model = SentenceTransformer(config.EMBEDDING_MODEL, local_files_only=True)
        except OSError:
            _model = SentenceTransformer(config.EMBEDDING_MODEL)
    return _model


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


def load_chunks() -> list[dict]:
    path = config.INDEX_DIR / "chunks.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_embeddings() -> None:
    chunks = load_chunks()
    texts = [f"passage: {c['title']} - {c['section']}. {c['text']}" for c in chunks]
    emb = _get_model().encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=True)
    np.save(config.INDEX_DIR / "embeddings.npy", emb.astype(np.float32))


class Retriever:
    def __init__(self, mode: str = config.RETRIEVAL_MODE):
        from rank_bm25 import BM25Okapi
        self.mode = mode
        self.chunks = load_chunks()
        self.emb = np.load(config.INDEX_DIR / "embeddings.npy")
        self.bm25 = BM25Okapi([tokenize(f"{c['title']} {c['section']} {c['text']}") for c in self.chunks])

    def search(self, query: str, k: int = config.TOP_K, pool: int = 30) -> list[dict]:
        q = _get_model().encode([f"query: {query}"], normalize_embeddings=True)[0]
        dense = self.emb @ q
        dense_rank = np.argsort(-dense)[:pool]
        if self.mode == "dense":
            order = list(dense_rank[:k])
        else:
            lex = self.bm25.get_scores(tokenize(query))
            lex_rank = np.argsort(-lex)[:pool]
            fused: dict[int, float] = {}
            for rank_list in (dense_rank, lex_rank):
                for r, idx in enumerate(rank_list):
                    fused[int(idx)] = fused.get(int(idx), 0.0) + 1.0 / (60 + r + 1)
            order = sorted(fused, key=fused.get, reverse=True)[:k]
        return [{**self.chunks[i], "dense_score": float(dense[i])} for i in order]

    def best_dense_score(self, query: str) -> float:
        q = _get_model().encode([f"query: {query}"], normalize_embeddings=True)[0]
        return float(np.max(self.emb @ q))
