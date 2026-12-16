"""Outils de l'agent : schémas JSON, classement par effet et exécution.

Effets :
  READ  : lecture seule, exécuté directement
  CALC  : calcul sans effet de bord, exécuté directement
  WRITE : modifie le projet ; JAMAIS exécuté sans confirmation de l'utilisateur
"""
from __future__ import annotations

from .cloud_env import BASIC_ROLES, PUBLIC_MEMBERS, RESOURCE_TYPES, ChangeError, CloudEnv

READ, CALC, WRITE = "READ", "CALC", "WRITE"

CHANGE_PROPERTIES = {
    "action": {"type": "string", "enum": ["create", "update", "delete"]},
    "resource_type": {"type": "string", "enum": RESOURCE_TYPES},
    "name": {"type": "string", "description": "Nom de la ressource (vide pour iam_binding)."},
    "params": {
        "type": "object",
        "description": (
            "Champs à créer ou modifier. vm : machine_type, region, status (RUNNING|STOPPED), labels. "
            "bucket : region, storage_class (STANDARD|NEARLINE|COLDLINE|ARCHIVE), size_gb, versioning (bool), labels. "
            "disk : size_gb, region, attached_to. firewall : port (int), source (CIDR), target. "
            "iam_binding : member, role, resource (obligatoires, aussi pour delete)."
        ),
    },
}

SCHEMAS = {
    "search_docs": {
        "effect": READ,
        "description": "Recherche dans la documentation officielle Google Cloud. Retourne des extraits numérotés avec leur URL.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "La question ou les mots-clés à chercher."}},
            "required": ["query"]},
    },
    "list_resources": {
        "effect": READ,
        "description": "Liste les ressources du projet simulé (VM, disques, buckets, pare-feu, liaisons IAM) avec leurs attributs, dont l'utilisation CPU moyenne sur 7 jours des VM.",
        "parameters": {"type": "object", "properties": {
            "resource_type": {"type": "string", "enum": ["all", "vm", "disk", "bucket", "firewall", "iam_binding"]}},
            "required": ["resource_type"]},
    },
    "estimate_cost": {
        "effect": CALC,
        "description": "Coût mensuel (fictif) du projet par ressource. Avec 'change', calcule aussi le coût après ce changement, sans l'appliquer.",
        "parameters": {"type": "object", "properties": {
            "change": {"type": "object", "properties": CHANGE_PROPERTIES,
                       "description": "Changement à évaluer (facultatif)."}},
            "required": []},
    },
    "check_iam_policy": {
        "effect": READ,
        "description": "Audit de sécurité : accès publics, rôles de base (owner/editor) trop larges, comptes de service privilégiés, ports SSH/RDP ouverts à Internet.",
        "parameters": {"type": "object", "properties": {
            "resource": {"type": "string", "description": "Nom d'une ressource, ou 'all'."}},
            "required": ["resource"]},
    },
    "apply_change": {
        "effect": WRITE,
        "description": "Propose UN changement (création, modification ou suppression). Un plan est montré à l'utilisateur, qui doit confirmer avant exécution. Les règles métier peuvent le refuser.",
        "parameters": {"type": "object", "properties": CHANGE_PROPERTIES,
                       "required": ["action", "resource_type"]},
    },
    "undo_change": {
        "effect": WRITE,
        "description": "Annule le dernier changement appliqué (impossible après une suppression). Demande confirmation.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def openai_tools(names: list[str]) -> list[dict]:
    """Format « tools » de l'API compatible OpenAI."""
    return [{"type": "function", "function": {
        "name": n, "description": SCHEMAS[n]["description"], "parameters": SCHEMAS[n]["parameters"]}}
        for n in names]


def effect(name: str) -> str:
    return SCHEMAS[name]["effect"]


# ---------------------------------------------------------------------- exécution
def _list_resources(env: CloudEnv, resource_type: str = "all", **_):
    s = env.state
    mapping = {"vm": "vms", "disk": "disks", "bucket": "buckets", "firewall": "firewall", "iam_binding": "iam"}
    if resource_type in (None, "all"):
        return {k: s[v] for k, v in mapping.items()}
    if resource_type not in mapping:
        raise ChangeError(f"resource_type inconnu : {resource_type}")
    return {resource_type: s[mapping[resource_type]]}


def _estimate_cost(env: CloudEnv, change: dict | None = None, **_):
    out = env.cost_breakdown()
    if change:
        plan = env.plan(change)
        out["after_change"] = {"total_eur_month": plan["cost_after_eur_month"],
                               "delta_eur_month": plan["cost_delta_eur_month"],
                               "violations": plan["violations"]}
    return out


def _check_iam_policy(env: CloudEnv, resource: str = "all", **_):
    findings = []
    for b in env.state["iam"]:
        if resource not in (None, "all") and b["resource"] != resource:
            continue
        if b["member"] in PUBLIC_MEMBERS:
            findings.append({"gravite": "critique", "liaison": b,
                             "probleme": "Accès public : toute personne (ou tout compte Google) peut lire les données."})
        elif b["member"].startswith("serviceAccount:") and b["role"] in BASIC_ROLES:
            findings.append({"gravite": "critique", "liaison": b,
                             "probleme": "Compte de service avec un rôle de base très large (owner/editor)."})
        elif b["role"] in BASIC_ROLES and b["member"].startswith("user:") and b["role"] != "roles/owner":
            findings.append({"gravite": "élevée", "liaison": b,
                             "probleme": "Rôle de base editor : préférer un rôle prédéfini limité (moindre privilège)."})
    for f in env.state["firewall"]:
        if resource not in (None, "all") and f["target"] != resource and f["name"] != resource:
            continue
        if f["source"] == "0.0.0.0/0" and f["port"] in (22, 3389):
            findings.append({"gravite": "critique", "pare_feu": f,
                             "probleme": "Port d'administration ouvert à tout Internet."})
    return {"findings": findings, "nb": len(findings)}


def run_read_tool(name: str, args: dict, env: CloudEnv, retriever=None):
    """Exécute un outil READ/CALC. Les erreurs sont levées puis renvoyées au modèle par la boucle."""
    if name == "search_docs":
        if retriever is None:
            raise ChangeError("la recherche documentaire n'est pas disponible à ce niveau")
        hits = retriever.search(args.get("query", ""))
        return {"results": [{"n": i + 1, "url": h["url"], "titre": h["title"], "section": h["section"],
                             "extrait": h["text"][:900], "score": round(h["dense_score"], 3)}
                            for i, h in enumerate(hits)]}
    if name == "list_resources":
        return _list_resources(env, **args)
    if name == "estimate_cost":
        return _estimate_cost(env, **args)
    if name == "check_iam_policy":
        return _check_iam_policy(env, **args)
    raise ChangeError(f"outil inconnu : {name}")
