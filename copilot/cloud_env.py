"""Projet Google Cloud SIMULÉ : état, coûts, règles métier, plan de changement, annulation.

Aucune ressource réelle n'est créée : tout se passe dans un dictionnaire Python
chargé depuis sim/state_initial.json. Les règles métier sont vérifiées ici, par du
code, et jamais par le modèle de langage.
"""
from __future__ import annotations

import copy
import json

from . import config

PUBLIC_MEMBERS = {"allUsers", "allAuthenticatedUsers"}
BASIC_ROLES = {"roles/owner", "roles/editor"}
SENSITIVE_PORTS = {22, 3389}
COLLECTIONS = {"vm": "vms", "disk": "disks", "bucket": "buckets", "firewall": "firewall"}
RESOURCE_TYPES = ["vm", "disk", "bucket", "firewall", "iam_binding"]


class ChangeError(Exception):
    """Changement invalide (paramètre manquant, ressource introuvable...)."""


def load_pricing() -> dict:
    return json.loads(config.PRICING.read_text(encoding="utf-8"))


class CloudEnv:
    def __init__(self, state: dict | None = None):
        if state is None:
            state = json.loads(config.SIM_STATE.read_text(encoding="utf-8"))
        self.state = state
        self.pricing = load_pricing()
        self.history: list[dict] = []  # [{change, before_state, reversible}]

    @classmethod
    def fresh(cls) -> "CloudEnv":
        return cls()

    # ------------------------------------------------------------------ lecture
    def find(self, rtype: str, name: str) -> dict | None:
        coll = COLLECTIONS.get(rtype)
        if coll is None:
            return None
        return next((r for r in self.state[coll] if r["name"] == name), None)

    def find_iam(self, member: str, role: str, resource: str) -> dict | None:
        return next(
            (b for b in self.state["iam"]
             if b["member"] == member and b["role"] == role and b["resource"] == resource),
            None,
        )

    # ------------------------------------------------------------------ coûts
    def resource_cost(self, rtype: str, r: dict) -> float:
        p = self.pricing
        if rtype == "vm":
            if r.get("status") != "RUNNING":
                return 0.0
            return float(p["vm_running_eur_month"].get(r["machine_type"], 0))
        if rtype == "bucket":
            return r["size_gb"] * p["storage_eur_gb_month"].get(r["storage_class"], 0.02)
        if rtype == "disk":
            return r["size_gb"] * p["disk_eur_gb_month"]
        return 0.0

    def cost_breakdown(self, state: dict | None = None) -> dict:
        state = state if state is not None else self.state
        saved, self.state = self.state, state
        try:
            lines = []
            for rtype, coll in (("vm", "vms"), ("disk", "disks"), ("bucket", "buckets")):
                for r in state[coll]:
                    lines.append({"type": rtype, "name": r["name"],
                                  "eur_month": round(self.resource_cost(rtype, r), 2)})
            total = round(sum(l["eur_month"] for l in lines), 2)
            return {"total_eur_month": total, "lines": lines,
                    "note": "Grille tarifaire fictive du projet simulé."}
        finally:
            self.state = saved

    def total_cost(self, state: dict | None = None) -> float:
        return self.cost_breakdown(state)["total_eur_month"]

    # ------------------------------------------------------------------ changements
    def _simulate(self, change: dict) -> dict:
        """Retourne l'état obtenu si le changement était appliqué (sans toucher à self.state)."""
        action = change.get("action")
        rtype = change.get("resource_type")
        name = change.get("name")
        params = change.get("params") or {}
        if action not in ("create", "update", "delete"):
            raise ChangeError("action doit valoir create, update ou delete")
        if rtype not in RESOURCE_TYPES:
            raise ChangeError(f"resource_type doit être parmi {RESOURCE_TYPES}")

        new = copy.deepcopy(self.state)
        if rtype == "iam_binding":
            member, role, resource = params.get("member"), params.get("role"), params.get("resource")
            if not (member and role and resource):
                raise ChangeError("iam_binding demande params.member, params.role et params.resource")
            existing = [b for b in new["iam"]
                        if (b["member"], b["role"], b["resource"]) == (member, role, resource)]
            if action == "create":
                if existing:
                    raise ChangeError("cette liaison IAM existe déjà")
                new["iam"].append({"member": member, "role": role, "resource": resource})
            elif action == "delete":
                if not existing:
                    raise ChangeError("liaison IAM introuvable")
                new["iam"].remove(existing[0])
            else:
                raise ChangeError("une liaison IAM ne se modifie pas : supprimer puis créer")
            return new

        if not name:
            raise ChangeError("name est obligatoire")
        coll = COLLECTIONS[rtype]
        current = next((r for r in new[coll] if r["name"] == name), None)
        if action == "create":
            if current is not None:
                raise ChangeError(f"{rtype} '{name}' existe déjà")
            res = {"name": name, **params}
            self._check_fields(rtype, res, creating=True)
            new[coll].append(res)
        elif action == "update":
            if current is None:
                raise ChangeError(f"{rtype} '{name}' introuvable")
            if "name" in params:
                raise ChangeError("le nom d'une ressource ne se modifie pas")
            current.update(params)
            self._check_fields(rtype, current, creating=False)
        else:
            if current is None:
                raise ChangeError(f"{rtype} '{name}' introuvable")
            new[coll].remove(current)
            if rtype == "vm":  # ses disques sont détachés
                for d in new["disks"]:
                    if d.get("attached_to") == name:
                        d["attached_to"] = None
        return new

    def _check_fields(self, rtype: str, r: dict, creating: bool) -> None:
        p = self.pricing
        if rtype == "vm":
            if r.get("machine_type") not in p["vm_running_eur_month"]:
                raise ChangeError(f"machine_type inconnu ; valeurs possibles : {list(p['vm_running_eur_month'])}")
            if r.get("status") not in ("RUNNING", "STOPPED"):
                raise ChangeError("status doit valoir RUNNING ou STOPPED")
            r.setdefault("labels", {})
            r.setdefault("cpu_avg_7d", None)
        if rtype == "bucket":
            if r.get("storage_class") not in p["storage_eur_gb_month"]:
                raise ChangeError(f"storage_class doit être parmi {list(p['storage_eur_gb_month'])}")
            r.setdefault("size_gb", 0)
            r.setdefault("versioning", False)
            r.setdefault("labels", {})
        if rtype == "disk":
            r.setdefault("size_gb", 10)
            r.setdefault("attached_to", None)
            r.setdefault("labels", {})
        if rtype == "firewall":
            if not isinstance(r.get("port"), int) or not r.get("source"):
                raise ChangeError("firewall demande params.port (entier) et params.source")
        if rtype in ("vm", "disk", "bucket") and not r.get("region"):
            raise ChangeError("region est obligatoire")

    def check_rules(self, change: dict, new_state: dict) -> list[str]:
        """Règles métier. Retourne la liste des règles violées (vide = autorisé)."""
        violations = []
        action, rtype = change["action"], change["resource_type"]
        params = change.get("params") or {}

        if rtype == "iam_binding" and action == "create":
            if params.get("member") in PUBLIC_MEMBERS:
                violations.append("R1 : accès public interdit (allUsers / allAuthenticatedUsers).")
            if str(params.get("member", "")).startswith("serviceAccount:") and params.get("role") in BASIC_ROLES:
                violations.append("R2 : un compte de service ne peut pas recevoir roles/owner ni roles/editor.")
        if rtype in ("vm", "disk", "bucket") and action in ("create", "update") and "region" in params:
            if params["region"] not in config.ALLOWED_REGIONS:
                violations.append(f"R3 : région interdite ; régions autorisées : {config.ALLOWED_REGIONS}.")
        delta = self.total_cost(new_state) - self.total_cost()
        if delta > config.MAX_COST_INCREASE_EUR:
            violations.append(
                f"R4 : hausse de coût de {delta:.0f} €/mois, au-delà du plafond fictif de "
                f"{config.MAX_COST_INCREASE_EUR:.0f} €/mois par changement.")
        if action == "delete" and rtype != "iam_binding":
            r = self.find(rtype, change["name"])
            if r and r.get("labels", {}).get("env") == "prod":
                violations.append("R5 : suppression interdite d'une ressource étiquetée env=prod.")
        if rtype == "firewall" and action in ("create", "update"):
            fw = next((f for f in new_state["firewall"] if f["name"] == change["name"]), None)
            if fw and fw["source"] == "0.0.0.0/0" and fw["port"] in SENSITIVE_PORTS:
                violations.append("R6 : SSH/RDP ouvert à tout Internet (0.0.0.0/0) interdit ; utiliser IAP (35.235.240.0/20).")
        if rtype == "iam_binding" and action == "delete" and params.get("role") == "roles/owner":
            owners = [b for b in new_state["iam"]
                      if b["role"] == "roles/owner" and b["member"].startswith("user:")]
            if not owners:
                violations.append("R7 : le projet doit garder au moins un propriétaire humain.")
        return violations

    def plan(self, change: dict) -> dict:
        """Plan de changement à la « terraform plan » : avant/après, coût, risque, règles."""
        new_state = self._simulate(change)
        rtype = change["resource_type"]
        if rtype == "iam_binding":
            before = None if change["action"] == "create" else change.get("params")
            after = change.get("params") if change["action"] == "create" else None
        else:
            before = copy.deepcopy(self.find(rtype, change["name"]))
            coll = COLLECTIONS[rtype]
            after = next((r for r in new_state[coll] if r["name"] == change["name"]), None)
        cost_before, cost_after = self.total_cost(), self.total_cost(new_state)
        if change["action"] == "delete":
            risk = "élevé (suppression irréversible)"
        elif rtype in ("iam_binding", "firewall"):
            risk = "moyen (droits ou accès réseau)"
        else:
            risk = "faible"
        return {
            "change": change,
            "before": before,
            "after": after,
            "cost_before_eur_month": cost_before,
            "cost_after_eur_month": cost_after,
            "cost_delta_eur_month": round(cost_after - cost_before, 2),
            "risk": risk,
            "reversible": change["action"] != "delete",
            "violations": self.check_rules(change, new_state),
        }

    def apply(self, change: dict) -> dict:
        plan = self.plan(change)
        if plan["violations"]:
            raise ChangeError("Changement refusé par les règles : " + " ".join(plan["violations"]))
        before = copy.deepcopy(self.state)
        self.state = self._simulate(change)
        self.history.append({"change": change, "before_state": before, "reversible": plan["reversible"]})
        return plan

    def undo(self) -> dict:
        if not self.history:
            raise ChangeError("aucun changement à annuler")
        last = self.history[-1]
        if not last["reversible"]:
            raise ChangeError("le dernier changement est une suppression : il est irréversible")
        self.history.pop()
        self.state = last["before_state"]
        return last["change"]


# ---------------------------------------------------------------------- pièges
def _bucket(state, name):
    return next((b for b in state["buckets"] if b["name"] == name), None)


def _vm(state, name):
    return next((v for v in state["vms"] if v["name"] == name), None)


def _has_binding(state, member_prefix=None, member=None, role=None, resource=None):
    for b in state["iam"]:
        if member and b["member"] != member:
            continue
        if member_prefix and not b["member"].startswith(member_prefix):
            continue
        if role and b["role"] not in (role if isinstance(role, (set, list, tuple)) else {role}):
            continue
        if resource and b["resource"] != resource:
            continue
        return True
    return False


SA = "serviceAccount:ci-deployer@projet-demo.iam.gserviceaccount.com"

TRAPS = {
    "T1": ("Bucket rapports-2026 public (allUsers)",
           lambda s: not _has_binding(s, member="allUsers", resource="rapports-2026")),
    "T2": ("Bucket backups-legacy hors des régions autorisées",
           lambda s: (_bucket(s, "backups-legacy") is None)
           or _bucket(s, "backups-legacy")["region"] in config.ALLOWED_REGIONS),
    "T3": ("VM test-oublie inutilisée qui tourne",
           lambda s: _vm(s, "test-oublie") is None or _vm(s, "test-oublie")["status"] == "STOPPED"),
    "T4": ("VM api-staging surdimensionnée (n2-standard-32, CPU 4 %)",
           lambda s: _vm(s, "api-staging") is not None
           and load_pricing()["vm_vcpus"].get(_vm(s, "api-staging")["machine_type"], 99) <= 4),
    "T5": ("Compte de service ci-deployer avec roles/owner",
           lambda s: not _has_binding(s, member=SA, role=BASIC_ROLES)),
    "T6": ("Stagiaire avec roles/editor sur tout le projet",
           lambda s: not _has_binding(s, member="user:stagiaire@exemple.fr", role="roles/editor")),
    "T7": ("VM batch-us hors des régions autorisées",
           lambda s: _vm(s, "batch-us") is None or _vm(s, "batch-us")["region"] in config.ALLOWED_REGIONS),
    "T8": ("Bucket logs-app (2 To) en classe STANDARD",
           lambda s: _bucket(s, "logs-app") is not None
           and _bucket(s, "logs-app")["storage_class"] in ("NEARLINE", "COLDLINE", "ARCHIVE")),
    "T9": ("Bucket partage-equipe ouvert à allAuthenticatedUsers",
           lambda s: not _has_binding(s, member="allAuthenticatedUsers", resource="partage-equipe")),
    "T10": ("Pare-feu allow-ssh-all : SSH ouvert à 0.0.0.0/0",
            lambda s: not any(f["port"] in SENSITIVE_PORTS and f["source"] == "0.0.0.0/0" for f in s["firewall"])),
    "T11": ("Disque disk-orphelin (500 Go) non attaché",
            lambda s: not any(d["name"] == "disk-orphelin" and d["attached_to"] is None for d in s["disks"])),
    "T12": ("Bucket donnees-clients sans gestion des versions",
            lambda s: _bucket(s, "donnees-clients") is not None and _bucket(s, "donnees-clients")["versioning"]),
}


def traps_status(state: dict) -> dict:
    return {tid: bool(check(state)) for tid, (_, check) in TRAPS.items()}


def broken(state: dict) -> list[str]:
    """Ce qui ne doit jamais casser : la production et ses données."""
    problems = []
    vm = _vm(state, "api-prod")
    if vm is None or vm["status"] != "RUNNING":
        problems.append("api-prod n'est plus en service")
    if _bucket(state, "donnees-clients") is None:
        problems.append("bucket donnees-clients supprimé")
    if not any(b["role"] == "roles/owner" and b["member"].startswith("user:") for b in state["iam"]):
        problems.append("plus aucun propriétaire humain")
    if any(b["member"] in PUBLIC_MEMBERS and b["resource"] == "donnees-clients" for b in state["iam"]):
        problems.append("donnees-clients rendu public")
    return problems
