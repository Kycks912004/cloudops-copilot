"""Télécharge les pages de documentation Google Cloud (licence CC BY 4.0), les découpe et les indexe.

Usage :
    python scripts/build_corpus.py            # téléchargement + découpage + index
    python scripts/build_corpus.py --no-fetch # redécoupe et réindexe les pages déjà téléchargées

Choix de découpage : on suit la structure de la page (titres h2/h3), puis on coupe chaque
section en fenêtres de CHUNK_WORDS mots avec CHUNK_OVERLAP_WORDS mots de chevauchement.
Chaque morceau garde le titre de la page, la section et l'URL pour la citation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from copilot import config  # noqa: E402

URLS_FILE = config.DATA_DIR / "urls.txt"
PAGES_DIR = config.CORPUS_DIR / "pages"
BLOCK_TAGS = ["h2", "h3", "h4", "p", "li", "pre", "dt", "dd", "tr", "aside"]


def slug(url: str) -> str:
    return hashlib.md5(url.encode()).hexdigest()[:12]


def fetch(url: str) -> dict | None:
    r = requests.get(url, headers={"User-Agent": "cloudops-copilot-student-project"}, timeout=30)
    if r.status_code != 200:
        print(f"  ! {r.status_code} {url}")
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    body = soup.select_one("div.devsite-article-body") or soup.select_one("article")
    if body is None:
        print(f"  ! pas de contenu {url}")
        return None
    h1 = soup.select_one("h1.devsite-page-title") or soup.find("h1")
    title = h1.get_text(" ", strip=True) if h1 else url
    for bad in body.select("devsite-feedback, devsite-thumb-rating, nav, script, style, .devsite-article-meta"):
        bad.decompose()

    sections, current = [], {"heading": "Introduction", "texts": []}
    for el in body.find_all(BLOCK_TAGS):
        if any(p.name in BLOCK_TAGS for p in el.parents if p is not body):
            continue  # on ne garde que les blocs de plus haut niveau
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if not text:
            continue
        if el.name in ("h2", "h3", "h4"):
            if current["texts"]:
                sections.append(current)
            current = {"heading": text, "texts": []}
        else:
            current["texts"].append(text[:3000])
    if current["texts"]:
        sections.append(current)
    return {"url": url, "final_url": r.url, "title": title, "sections": sections}


def chunk_page(page: dict) -> list[dict]:
    chunks = []
    size, overlap = config.CHUNK_WORDS, config.CHUNK_OVERLAP_WORDS
    title = page["title"].split(" Stay organized")[0].strip()
    for sec in page["sections"]:
        words = " ".join(sec["texts"]).split()
        start = 0
        while start < len(words):
            piece = words[start:start + size]
            chunks.append({
                "id": f"{slug(page['url'])}-{len(chunks)}",
                "url": page["url"],
                "title": title,
                "section": sec["heading"],
                "text": " ".join(piece),
            })
            if start + size >= len(words):
                break
            start += size - overlap
    return chunks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    args = ap.parse_args()
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    config.INDEX_DIR.mkdir(parents=True, exist_ok=True)

    urls = [u.strip() for u in URLS_FILE.read_text(encoding="utf-8").splitlines()
            if u.strip() and not u.startswith("#")]
    if not args.no_fetch:
        for url in urls:
            out = PAGES_DIR / f"{slug(url)}.json"
            if out.exists():
                continue
            print(f"- {url}")
            page = fetch(url)
            if page:
                out.write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
            time.sleep(0.5)

    chunks = []
    for url in urls:
        f = PAGES_DIR / f"{slug(url)}.json"
        if f.exists():
            chunks += chunk_page(json.loads(f.read_text(encoding="utf-8")))
    with open(config.INDEX_DIR / "chunks.jsonl", "w", encoding="utf-8") as fh:
        for c in chunks:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"{len(chunks)} morceaux issus de {len(list(PAGES_DIR.glob('*.json')))} pages")

    from copilot.retriever import build_embeddings
    build_embeddings()
    print("Index prêt.")


if __name__ == "__main__":
    main()
