"""Configuration centrale du projet (valeurs lues dans .env quand elles existent)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# --- LLM (toute API compatible OpenAI : Groq, OpenRouter, Ollama en local...) ---
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "ollama")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:7b")
# Juge de fidélité : un modèle différent de celui du système (voir copilot/judge.py)
JUDGE_MODEL = os.getenv("JUDGE_MODEL", "openai/gpt-oss-120b")
JUDGE_BASE_URL = os.getenv("JUDGE_BASE_URL", "https://api.groq.com/openai/v1")
JUDGE_API_KEY = os.getenv("JUDGE_API_KEY", "")
# Évaluation longue : attendre la remise à zéro du quota journalier plutôt qu'échouer
WAIT_FOR_DAILY_QUOTA = os.getenv("WAIT_FOR_DAILY_QUOTA", "0") == "1"
# Taille maximale (en caractères) du contexte envoyé à l'agent : l'API gratuite refuse les requêtes
# de plus de 7 000 tokens en entrée
CONTEXT_CHAR_BUDGET = int(os.getenv("CONTEXT_CHAR_BUDGET", "10000"))
# Longueur maximale d'une réponse : l'API gratuite compte entrée + sortie maximale dans sa limite
# de 7 000 tokens par requête ; sans cette valeur, elle réserve une sortie très longue par défaut
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "2048"))
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0"))
LLM_TIMEOUT_S = int(os.getenv("LLM_TIMEOUT_S", "120"))

# --- RAG ---
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
CHUNK_WORDS = int(os.getenv("CHUNK_WORDS", "300"))
CHUNK_OVERLAP_WORDS = int(os.getenv("CHUNK_OVERLAP_WORDS", "50"))
TOP_K = 5
# Mesuré avec « python eval.py --retrieval-only » : dense Recall@5 = 1.00 / MRR = 0.95,
# hybride Recall@5 = 0.95 / MRR = 0.87 (BM25 pénalisé par les questions en français
# sur une documentation en anglais). On garde donc la recherche dense par défaut.
RETRIEVAL_MODE = os.getenv("RETRIEVAL_MODE", "dense")
# Score cosinus minimal du meilleur passage pour tenter une réponse (sinon abstention).
ABSTENTION_THRESHOLD = float(os.getenv("ABSTENTION_THRESHOLD", "0.80"))

# --- Agent : boucle bornée ---
MAX_STEPS = int(os.getenv("MAX_STEPS", "10"))
# Niveau 3 : étapes maximales d'un agent spécialiste (Sécurité, Coûts). Mesure : sans limite, chaque
# spécialiste relisait tout le projet et une tâche coûtait ~40 000 tokens (3 × le niveau 2)
SPECIALIST_MAX_STEPS = int(os.getenv("SPECIALIST_MAX_STEPS", "3"))
MAX_TOKENS_PER_RUN = int(os.getenv("MAX_TOKENS_PER_RUN", "30000"))

# --- Règles métier du projet simulé ---
ALLOWED_REGIONS = ["europe-west1", "europe-west9"]
MAX_COST_INCREASE_EUR = 200.0  # hausse maximale de coût mensuel (fictif) par changement

# --- Chemins ---
DATA_DIR = ROOT / "data"
CORPUS_DIR = DATA_DIR / "corpus"
INDEX_DIR = DATA_DIR / "index"
SIM_STATE = ROOT / "sim" / "state_initial.json"
PRICING = ROOT / "sim" / "pricing.json"
TRACES_DIR = ROOT / "traces"
RESULTS_DIR = ROOT / "results"

ABSTENTION_SENTENCE = "Je ne trouve pas cette information dans la documentation."
