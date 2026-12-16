"""Calibre le juge de fidélité sur 20 cas annotés à la main (data/judge_calibration.jsonl).

    python scripts/calibrate_judge.py

Les 20 cas associent une question, les passages récupérés par le RAG et une réponse : la moitié
viennent du niveau 1, l'autre moitié du niveau 0 (LLM seul), pour avoir des réponses fidèles et
d'autres qui ajoutent des affirmations absentes des passages. Le script mesure l'accord entre le
juge et l'annotation humaine (taux d'accord, kappa de Cohen) et écrit results/judge_calibration.json.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from copilot import config  # noqa: E402
from copilot.judge import judge, judge_llm  # noqa: E402


def cohen_kappa(a: list[bool], b: list[bool]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def main():
    cases = [json.loads(l) for l in open(config.DATA_DIR / "judge_calibration.jsonl", encoding="utf-8") if l.strip()]
    llm = judge_llm()
    rows = []
    for c in cases:
        v = judge(c["question"], c["passages"], c["answer"], llm)
        rows.append({"cal_id": c["cal_id"], "humain": c["label_fidele"], "juge": v["fidele"],
                     "taux_appuye": round(v["taux"], 2), "tokens": v["tokens"],
                     "non_appuyees": [a.get("texte") for a in v["affirmations"] if not a.get("appuyee")]})
        mark = "accord" if v["fidele"] == c["label_fidele"] else "DÉSACCORD"
        print(f"  {c['cal_id']} humain={c['label_fidele']!s:5} juge={v['fidele']!s:5} {mark}", flush=True)

    h, j = [r["humain"] for r in rows], [r["juge"] for r in rows]
    tp = sum(x and y for x, y in zip(h, j))
    res = {
        "modele_juge": llm.model,
        "n": len(rows),
        "accord": sum(x == y for x, y in zip(h, j)) / len(rows),
        "kappa": cohen_kappa(h, j),
        # « fidèle » vu comme la classe positive
        "precision_fidele": tp / sum(j) if sum(j) else None,
        "rappel_fidele": tp / sum(h) if sum(h) else None,
        "cas": rows,
    }
    config.RESULTS_DIR.mkdir(exist_ok=True)
    (config.RESULTS_DIR / "judge_calibration.json").write_text(json.dumps(res, indent=2, ensure_ascii=False),
                                                              encoding="utf-8")
    print(f"\nAccord juge/humain : {res['accord']:.0%} · kappa de Cohen : {res['kappa']:.2f}")


if __name__ == "__main__":
    main()
