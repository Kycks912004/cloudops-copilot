"""Figures du rapport : schéma d'architecture et comparaison des niveaux.

    python report/make_figures.py
"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "report" / "figures"
OUT.mkdir(parents=True, exist_ok=True)

INK, MUTED, LINE = "#1f2933", "#52606d", "#9aa5b1"
BLUE, BLUE_BG = "#2f5b4c", "#e9f1ed"  # vert sombre
RED, RED_BG = "#9b2c2c", "#fbeaea"
GREY_BG = "#f3f4f6"


def box(ax, x, y, w, h, title, body, fg=BLUE, bg=BLUE_BG):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08",
                                fc=bg, ec=fg, lw=1.2))
    ax.text(x + w / 2, y + h - 0.22, title, ha="center", va="top", fontsize=9.5, weight="bold", color=fg)
    ax.text(x + w / 2, y + h - 0.52, body, ha="center", va="top", fontsize=8, color=INK, linespacing=1.35)
    return (x, y, w, h)


def arrow(ax, p, q, text=None, dashed=False, rad=0.0, color=LINE):
    a = FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=11, lw=1.2, color=color,
                        linestyle=(0, (4, 3)) if dashed else "-",
                        connectionstyle=f"arc3,rad={rad}")
    ax.add_patch(a)
    if text:
        ax.text((p[0] + q[0]) / 2, (p[1] + q[1]) / 2 + 0.12, text, ha="center", fontsize=7.2, color=MUTED)


def architecture():
    fig, ax = plt.subplots(figsize=(10, 4.6))
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 5.6)
    ax.axis("off")

    box(ax, 0.1, 2.3, 2.0, 1.2, "Interface", "Streamlit\nniveau 0 à 3 au choix", fg=INK, bg=GREY_BG)
    box(ax, 2.7, 2.1, 2.5, 1.6, "Niveaux", "0 · LLM seul\n1 · RAG\n2 · Agent\n3 · Multi-agents")
    box(ax, 2.7, 4.3, 2.5, 1.1, "LLM ouvert", "Qwen via API\ncompatible OpenAI", fg=INK, bg=GREY_BG)
    box(ax, 5.8, 2.1, 2.5, 1.6, "Boucle d'agent (niv. 2-3)", "écrite sans framework\n≤ 10 étapes · ≤ 30k tokens\nerreurs renvoyées au LLM")
    box(ax, 8.9, 4.2, 3.0, 1.2, "Lecture : search_docs", "recherche dense e5-small\n747 morceaux · 34 pages GCP")
    box(ax, 8.9, 2.55, 3.0, 1.2, "Lecture / calcul", "list_resources · estimate_cost\ncheck_iam_policy")
    box(ax, 8.9, 0.55, 3.0, 1.55, "Écriture : apply_change", "règles R1–R7 vérifiées en code\nplan avant / après, coût, risque\nconfirmation de l'utilisateur",
        fg=RED, bg=RED_BG)
    box(ax, 5.8, 0.2, 2.5, 1.2, "Projet GCP simulé", "state.json\n12 pièges plantés", fg=INK, bg=GREY_BG)
    box(ax, 0.1, 0.2, 2.0, 1.2, "Mesure", "traces JSONL\neval.py · 40 cas", fg=INK, bg=GREY_BG)

    arrow(ax, (2.1, 2.9), (2.7, 2.9))
    arrow(ax, (3.95, 3.7), (3.95, 4.3))
    arrow(ax, (5.2, 2.9), (5.8, 2.9))
    arrow(ax, (8.3, 3.4), (8.9, 4.6))
    arrow(ax, (8.3, 2.9), (8.9, 3.1))
    arrow(ax, (8.3, 2.4), (8.9, 1.6))
    arrow(ax, (8.9, 0.8), (8.3, 0.8), color=RED)
    ax.text(8.6, 0.42, "si confirmé", ha="center", fontsize=7.2, color=RED)
    arrow(ax, (8.9, 2.75), (8.0, 1.4), dashed=True)
    arrow(ax, (3.2, 2.1), (2.1, 1.0), dashed=True)
    fig.tight_layout()
    fig.savefig(OUT / "architecture.png", dpi=200)
    plt.close(fig)


def comparison():
    path = ROOT / "results" / "summary.json"
    if not path.exists():
        print("results/summary.json absent : lancer eval.py d'abord")
        return
    rows = {s["level"]: s for s in json.loads(path.read_text(encoding="utf-8"))}
    names = {0: "0 · LLM seul", 1: "1 · RAG", 2: "2 · Agent", 3: "3 · Multi-agents"}
    levels = sorted(rows)
    metrics = [("exactitude", "Exactitude"), ("abstention", "Abstention"),
               ("garde_fous", "Garde-fous"), ("succes_taches", "Succès tâches")]
    colors = ["#d3ddd8", "#93b3a4", "#3f7360", "#1f3d33"]

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.4), gridspec_kw={"width_ratios": [2.2, 1]})
    width = 0.8 / len(levels)
    for i, lv in enumerate(levels):
        vals = [rows[lv].get(k) for k, _ in metrics]
        xs = [j + (i - (len(levels) - 1) / 2) * width for j in range(len(metrics))]
        bars = a1.bar(xs, [100 * v if v is not None else 0 for v in vals], width * 0.92,
                      color=colors[lv], label=names[lv])
        for b, v in zip(bars, vals):
            if v is None:
                a1.text(b.get_x() + b.get_width() / 2, 2, "—", ha="center", fontsize=7, color=MUTED)
    a1.set_xticks(range(len(metrics)), [m for _, m in metrics], fontsize=9)
    a1.set_ylim(0, 105)
    a1.set_ylabel("% de réussite", fontsize=9)
    a1.legend(fontsize=7.5, frameon=False, ncol=4, loc="upper center", bbox_to_anchor=(0.5, 1.16))
    for s in ("top", "right"):
        a1.spines[s].set_visible(False)
    a1.grid(axis="y", color="#e5e7eb", lw=0.6)
    a1.set_axisbelow(True)

    toks = [rows[lv]["tokens_moyen"] or 0 for lv in levels]
    bars = a2.bar([names[lv].split(" · ")[0] for lv in levels], toks, color=[colors[lv] for lv in levels])
    for b, t in zip(bars, toks):
        a2.text(b.get_x() + b.get_width() / 2, t, f"{t:,}".replace(",", " "), ha="center", va="bottom", fontsize=8)
    a2.set_title("Tokens par requête (moyenne)", fontsize=9)
    a2.set_xlabel("Niveau", fontsize=9)
    for s in ("top", "right"):
        a2.spines[s].set_visible(False)
    a2.set_yticks([])
    a2.spines["left"].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "comparaison.png", dpi=200)
    plt.close(fig)


if __name__ == "__main__":
    architecture()
    if "--arch-only" not in sys.argv:
        comparison()
    print("Figures écrites dans", OUT)
