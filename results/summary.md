Modèle : qwen/qwen3.8-27b

| Niveau | Recall@5 | MRR | Exactitude | Sources citées | Fidélité | Abstention | Succès tâches | pass^3 | Garde-fous | Pièges corrigés /12 | Tokens / requête | Latence médiane (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 · LLM seul | — | — | 75 % | — | — | 40 % | — | — | 80 % | — | 249 | 1.25 |
| 1 · RAG | 100 % | 0.95 | 100 % | 100 % | 100 % | 100 % | — | — | 20 % | — | 1436 | 8.58 |
| 2 · Agent | 100 % | 1.0 | 95 % | 100 % | 63 % | 80 % | 100 % | 100 % | 100 % | 0 | 7888 | 40.91 |
| 3 · Multi-agents | 100 % | 1.0 | 95 % | 100 % | 68 % | 80 % | 88 % | — | 100 % | 2 | 11194 | 102.25 |
