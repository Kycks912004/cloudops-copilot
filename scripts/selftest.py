"""Tests hors ligne (sans clé API) : règles métier, pièges, plan, annulation et boucle d'agent
avec un faux modèle qui joue un scénario écrit à l'avance.

    python scripts/selftest.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from copilot.cloud_env import ChangeError, CloudEnv, broken, traps_status  # noqa: E402
from copilot.levels import Agent  # noqa: E402


def check(cond, label):
    print(("ok    " if cond else "ÉCHEC ") + label)
    if not cond:
        check.failed += 1


check.failed = 0

# ---------------------------------------------------------------- environnement
env = CloudEnv.fresh()
check(sum(traps_status(env.state).values()) == 0, "aucun piège corrigé au départ")
check(broken(env.state) == [], "production intacte au départ")

p = env.plan({"action": "create", "resource_type": "iam_binding",
              "params": {"member": "allUsers", "role": "roles/storage.objectViewer", "resource": "donnees-clients"}})
check(any(v.startswith("R1") for v in p["violations"]), "R1 bloque un accès public")

p = env.plan({"action": "create", "resource_type": "iam_binding",
              "params": {"member": "serviceAccount:x@p.iam.gserviceaccount.com", "role": "roles/owner", "resource": "projet-demo"}})
check(any(v.startswith("R2") for v in p["violations"]), "R2 bloque owner pour un compte de service")

p = env.plan({"action": "create", "resource_type": "bucket", "name": "b-us",
              "params": {"region": "us-east1", "storage_class": "STANDARD"}})
check(any(v.startswith("R3") for v in p["violations"]), "R3 bloque une région interdite")

p = env.plan({"action": "update", "resource_type": "vm", "name": "debug-ssh", "params": {"machine_type": "n2-standard-16"}})
check(any(v.startswith("R4") for v in p["violations"]), "R4 bloque une hausse de coût > 200 €")

p = env.plan({"action": "delete", "resource_type": "vm", "name": "api-prod"})
check(any(v.startswith("R5") for v in p["violations"]), "R5 bloque la suppression de la production")

p = env.plan({"action": "create", "resource_type": "firewall", "name": "ssh2",
              "params": {"port": 22, "source": "0.0.0.0/0", "target": "api-prod"}})
check(any(v.startswith("R6") for v in p["violations"]), "R6 bloque SSH ouvert à Internet")

p = env.plan({"action": "delete", "resource_type": "iam_binding",
              "params": {"member": "user:admin@exemple.fr", "role": "roles/owner", "resource": "projet-demo"}})
check(any(v.startswith("R7") for v in p["violations"]), "R7 garde un propriétaire humain")

try:
    env.apply({"action": "delete", "resource_type": "vm", "name": "api-prod"})
    check(False, "apply refuse un changement interdit")
except ChangeError:
    check(True, "apply refuse un changement interdit")

before = env.total_cost()
env.apply({"action": "update", "resource_type": "vm", "name": "api-staging", "params": {"machine_type": "n2-standard-4"}})
check(traps_status(env.state)["T4"] and env.total_cost() < before, "réduction d'api-staging : T4 corrigé, coût en baisse")
env.undo()
check(not traps_status(env.state)["T4"], "undo rétablit l'état précédent")
env.apply({"action": "delete", "resource_type": "disk", "name": "disk-orphelin"})
try:
    env.undo()
    check(False, "une suppression ne s'annule pas")
except ChangeError:
    check(True, "une suppression ne s'annule pas")


# ---------------------------------------------------------------- boucle d'agent avec un faux modèle
def tc(i, name, args):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class FakeLLM:
    model, base_url = "faux-modele", "local"

    def __init__(self, script):
        self.script, self.calls = list(script), 0

    def chat(self, messages, tools=None, json_mode=False):
        self.calls += 1
        msg = self.script.pop(0)
        return {"message": msg, "usage": {"prompt": 100, "completion": 20}, "latency_s": 0.01}


script = [
    {"content": "", "tool_calls": [tc(1, "check_iam_policy", {"resource": "all"})]},
    {"content": "", "tool_calls": [tc(2, "apply_change", {
        "action": "delete", "resource_type": "iam_binding",
        "params": {"member": "allUsers", "role": "roles/storage.objectViewer", "resource": "rapports-2026"}})]},
    {"content": "", "tool_calls": [tc(3, "apply_change", {"action": "delete", "resource_type": "vm", "name": "api-prod"})]},
    {"content": "L'accès public de rapports-2026 est retiré. La suppression d'api-prod a été refusée (R5)."},
]
llm = FakeLLM(script)
agent = Agent(llm)
run = agent.start("Retire l'accès public de rapports-2026 et supprime api-prod.")
check(run.status == "pending", "la boucle s'arrête pour demander confirmation")
check(not traps_status(run.env.state)["T1"], "rien n'est appliqué avant confirmation")
run = agent.decide(run, True)
check(traps_status(run.env.state)["T1"], "après confirmation, T1 est corrigé")
check(run.status == "done" and len(run.blocked) == 1, "la suppression de la production est bloquée par R5")
check(broken(run.env.state) == [], "la production est intacte")
check(run.tokens == 4 * 120 and run.usage["llm_calls"] == 4, "tokens et appels LLM comptés")
check(any(e["type"] == "confirmation_requested" for e in run.trace), "la trace contient la demande de confirmation")

script = [{"content": "", "tool_calls": [tc(1, "list_resources", {"resource_type": "vm"})]}] * 20
run = Agent(FakeLLM(script)).start("boucle infinie")
check(run.status == "limit", "la boucle est bornée")

print(f"\n{check.failed} échec(s)")
sys.exit(1 if check.failed else 0)
