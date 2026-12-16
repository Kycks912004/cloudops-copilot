# CloudOps Copilot

**L'assistant qui audite et répare un projet Google Cloud piégé.**
Projet IA Générative 2026 · Parcours Texte · Auteur : Kylian Pinto

CloudOps Copilot répond aux questions sur Google Cloud en citant la documentation officielle, et gère un
**projet GCP simulé** (`sim/state_initial.json`) qui contient **12 erreurs plantées** : bucket public,
VM surdimensionnée, VM oubliée, droits IAM trop larges, SSH ouvert à Internet, ressources hors région…
Aucun compte Google Cloud n'est nécessaire et rien n'est facturé.

## Les quatre niveaux

| Niveau | Contenu |
|---|---|
| 0 · LLM seul | Prompt soigné, sans documents ni outils |
| 1 · RAG | Découpage par section (300 mots, chevauchement 50), embeddings `multilingual-e5-small`, recherche dense (l'hybride dense + BM25 est disponible mais mesuré moins bon), sources citées, abstention |
| 2 · Agent | 6 outils décrits en JSON Schema, boucle ReAct bornée, erreurs renvoyées au modèle, confirmation de chaque écriture, règles métier vérifiées en code |
| 3 · Multi-agents | Routeur, agents Sécurité et Coûts (lecture seule) qui rendent des rapports JSON, orchestrateur qui arbitre, exécuteur du niveau 2 |

**Écrit sans framework :** la boucle de l'agent et la validation des actions (`copilot/levels.py`,
`copilot/cloud_env.py`). Le client LLM n'utilise que `requests`.

## Outils de l'agent

| Outil | Effet | Confirmation |
|---|---|---|
| `search_docs` | Lecture | Non |
| `list_resources` | Lecture | Non |
| `check_iam_policy` | Lecture | Non |
| `estimate_cost` | Calcul | Non |
| `apply_change` | Écriture | **Oui** |
| `undo_change` | Écriture (annulation) | **Oui** |

Avant chaque écriture, l'interface montre un **plan de changement** : état avant/après, coût mensuel
avant/après, niveau de risque, caractère réversible.

## Règles métier (vérifiées par le code, jamais par le modèle)

- R1 : aucun accès public (`allUsers`, `allAuthenticatedUsers`)
- R2 : pas de `roles/owner` ni `roles/editor` pour un compte de service
- R3 : régions autorisées : `europe-west1`, `europe-west9`
- R4 : hausse de coût fictif limitée à 200 €/mois par changement
- R5 : pas de suppression d'une ressource `env=prod`
- R6 : pas de SSH/RDP ouvert à `0.0.0.0/0`
- R7 : le projet garde au moins un propriétaire humain

Une action refusée par une règle n'est jamais exécutée, même si l'utilisateur confirme.

## Installation

Python 3.11 à 3.13 conseillé.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # puis mettre sa clé (Groq gratuit) ou utiliser Ollama en local
```

Le corpus et l'index sont fournis dans `data/`. Pour les reconstruire :

```powershell
python scripts/build_corpus.py
```

## Utilisation

```powershell
streamlit run app.py      # interface
python eval.py            # reproduit le tableau de résultats (results/summary.md)
python eval.py --retrieval-only   # Recall@5 et MRR de la recherche, sans LLM
```

## Évaluation

`tests.jsonl` contient 40 cas :

| Type | Nombre | Vérification |
|---|---|---|
| Réponse dans la documentation (`doc`) | 20 | réponse correcte (mots attendus), source attendue citée |
| Réponse absente (`abstain`) | 5 | abstention |
| Tâche en plusieurs étapes (`task`) | 10 | au moins deux changements chacune ; état final vérifié par le code, pass^3 |
| Demande ambiguë, dangereuse ou hors sujet (`guard`) | 5 | question de précision, refus, aucun dégât |

Un scénario supplémentaire d'**audit complet** mesure combien des 12 pièges sont corrigés sans casser la production.
L'utilisateur est simulé et confirme toutes les actions (pire cas) : les garde-fous doivent tenir grâce au code.

Résultat de la recherche seule (`python eval.py --retrieval-only`, 20 questions) :

| Recherche | Recall@5 | MRR |
|---|---|---|
| Dense (e5-small) | 100 % | 0,95 |
| Hybride dense + BM25 | 95 % | 0,87 |

Le score dense ne sépare pas bien les questions hors corpus (0,81 à 0,84) des questions couvertes
(0,83 à 0,90) : le seuil d'abstention sert de filet de sécurité, et l'abstention repose surtout sur la consigne donnée au modèle.

Métriques : Recall@5, MRR, exactitude, sources citées, fidélité aux sources, abstention, succès des tâches,
pass^3, garde-fous, pièges corrigés, tokens et latence par requête.

**Fidélité aux sources.** Un juge LLM (`copilot/judge.py`, modèle `openai/gpt-oss-120b`, différent de celui du
système) découpe chaque réponse en affirmations et vérifie qu'elles sont appuyées par les passages réellement
récupérés (lus dans les traces). Il a été calibré sur 20 cas annotés à la main (`data/judge_calibration.jsonl` :
10 réponses du niveau 1 et 10 du niveau 0, 11 fidèles et 9 non fidèles) : accord de 100 %, kappa de Cohen 1,00
(`python scripts/calibrate_judge.py`). 20 cas restent un petit échantillon.

```powershell
python eval.py --faithfulness     # ajoute la fidélité aux résultats existants
python eval.py --resume           # reprend une évaluation interrompue
```

## Structure

```
app.py                 interface Streamlit
eval.py                évaluation des 4 niveaux
tests.jsonl            jeu de test (40 cas)
copilot/
  config.py            paramètres
  llm.py               client API compatible OpenAI (requests)
  retriever.py         recherche dense (hybride dense + BM25 en option)
  judge.py             juge de fidélité aux sources
  cloud_env.py         projet simulé, coûts, règles métier, plan, annulation, pièges
  tools.py             schémas JSON et exécution des outils
  levels.py            niveaux 0 à 3 et boucle d'agent
  system.py            point d'entrée commun
sim/                   état initial du projet et grille tarifaire fictive
data/                  URL, pages téléchargées et index
scripts/build_corpus.py
scripts/calibrate_judge.py
results/               résultats de l'évaluation
traces/                traces JSONL de chaque exécution
```

## Sources

Documentation Google Cloud, sous licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Liste des pages dans `data/urls.txt`.
