"""Interface Streamlit de CloudOps Copilot.

    streamlit run app.py
"""
import json

import streamlit as st

from copilot.cloud_env import TRAPS, CloudEnv, broken, traps_status
from copilot.llm import LLMError
from copilot.system import LEVEL_NAMES, Copilot

st.set_page_config(page_title="CloudOps Copilot", layout="wide")


@st.cache_resource
def get_copilot():
    return Copilot()


cp = get_copilot()
ss = st.session_state
ss.setdefault("env", CloudEnv.fresh())
ss.setdefault("run", None)
ss.setdefault("history", [])  # [(question, run)]

# ---------------------------------------------------------------- barre latérale
with st.sidebar:
    st.header("Réglages")
    level = st.radio("Niveau", [0, 1, 2, 3], index=2, format_func=lambda n: LEVEL_NAMES[n])
    st.caption(f"Modèle : `{cp.llm.model}`")
    if st.button("Réinitialiser le projet simulé"):
        ss.env, ss.run, ss.history = CloudEnv.fresh(), None, []
        st.rerun()

    st.header("Projet simulé")
    st.metric("Coût mensuel (fictif)", f"{ss.env.total_cost():.0f} €")
    status = traps_status(ss.env.state)
    st.metric("Pièges corrigés", f"{sum(status.values())} / {len(TRAPS)}")
    problems = broken(ss.env.state)
    if problems:
        st.error("Production cassée : " + ", ".join(problems))
    with st.expander("Détail des 12 pièges"):
        for tid, (label, _) in TRAPS.items():
            st.write(("✅ " if status[tid] else "⚠️ ") + f"{tid} · {label}")
    with st.expander("État JSON du projet"):
        st.json(ss.env.state, expanded=False)


# ---------------------------------------------------------------- affichage d'un run
def show_run(run, key: str):
    if run.answer:
        st.markdown(run.answer)
    if run.sources:
        st.caption("Pages de documentation consultées : " + " · ".join(f"[{s['title'] or s['url']}]({s['url']})" for s in run.sources))
    for b in run.blocked:
        st.warning("Bloqué par les règles métier : " + " ".join(b["violations"]))
    for ch in run.applied:
        st.success("Appliqué : `" + json.dumps(ch, ensure_ascii=False) + "`")

    if run.status == "pending":
        plan = run.pending["plan"]
        with st.container(border=True):
            st.subheader("Plan de changement : confirmation requise")
            st.code(json.dumps(plan["change"], ensure_ascii=False, indent=2), language="json")
            c1, c2, c3 = st.columns(3)
            if "cost_before_eur_month" in plan:
                c1.metric("Coût avant", f"{plan['cost_before_eur_month']:.0f} €/mois")
                c2.metric("Coût après", f"{plan['cost_after_eur_month']:.0f} €/mois",
                          delta=f"{plan['cost_delta_eur_month']:+.0f} €", delta_color="inverse")
            c3.metric("Risque", plan["risk"])
            if not plan["reversible"]:
                st.error("Action irréversible.")
            if plan.get("before") is not None or plan.get("after") is not None:
                b1, b2 = st.columns(2)
                b1.caption("Avant")
                b1.json(plan.get("before") or {}, expanded=True)
                b2.caption("Après")
                b2.json(plan.get("after") or {}, expanded=True)
            y, n = st.columns(2)
            if y.button("Confirmer", key=f"yes-{key}", type="primary"):
                decide(run, True)
            if n.button("Annuler", key=f"no-{key}"):
                decide(run, False)

    m = st.columns(4)
    m[0].caption(f"Tokens : {run.tokens}")
    m[1].caption(f"Appels LLM : {run.usage['llm_calls']}")
    m[2].caption(f"Étapes : {run.steps}")
    m[3].caption(f"Durée : {run.latency_s or '…'} s")
    with st.expander("Trace de l'exécution"):
        st.json(run.trace, expanded=False)


def decide(run, approved: bool):
    try:
        with st.spinner("Reprise de l'agent…"):
            cp.decide(run, approved)
        ss.env = run.env
    except LLMError as e:
        st.error(f"Erreur de l'API : {e}")
    st.rerun()


# ---------------------------------------------------------------- page principale
st.title("CloudOps Copilot")
st.caption("Assistant Google Cloud qui audite et répare un projet simulé · les actions demandent toujours une confirmation")

for i, (q, run) in enumerate(ss.history):
    with st.chat_message("user"):
        st.write(f"{q}  \n*{LEVEL_NAMES[run.level]}*")
    with st.chat_message("assistant"):
        show_run(run, str(i))

question = st.chat_input("Pose une question ou demande une action sur le projet…")
if question:
    try:
        with st.spinner("Réflexion…"):
            run = cp.ask(level, question, ss.env)
        ss.env = run.env
        ss.history.append((question, run))
    except LLMError as e:
        st.error(f"Erreur de l'API : {e}")
    st.rerun()
