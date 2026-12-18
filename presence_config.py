"""Présence (« joue à ») personnalisée du bot.

Limite Discord : la présence est globale au compte du bot, pas par
serveur. Il n'existe donc qu'une seule liste de textes pour tout le
bot ; seuls les gérants/administrateurs du serveur historique
(GUILD_ID) peuvent la modifier, via /config presence ou le dashboard.

La liste vit dans database/presence.json (volume persistant), donc
elle survit aux redéploiements sans variable d'environnement. Vide ou
absente = rotation par défaut de presentation.textes_presence.
PRESENCE_TEXTE / PRESENCE_ROTATION / PRESENCE_INTERVALLE_MINUTES
restent des replis (voir main._rotation_presence).

Placeholders dans les textes :
- {serveurs} : nombre de serveurs où le bot est présent
- {monnaie} : nom (pluriel) de la monnaie du serveur historique
"""
import json

from json_secours import charger_json, ecrire_json
import os
import re
import tempfile
import threading

_BASE = os.path.dirname(os.path.abspath(__file__))
from chemins_donnees import chemin_donnees as _chemin_donnees
_PATH = _chemin_donnees("presence.json")
_LOCK = threading.Lock()

TYPES_ACTIVITE = ("playing", "watching", "listening", "competing")
MAX_TEXTES = 12
MAX_LONGUEUR = 128  # limite Discord du nom d'activité
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
PLACEHOLDERS = ("serveurs", "monnaie")


def valider_textes(textes):
    """Valide/normalise une liste de textes. (liste, erreur|None).

    Chaque entrée : {"type": playing|watching|listening|competing,
    "texte": "..."} — un simple texte vaut type « playing ».
    Une liste vide est valide : elle réinitialise la rotation par défaut.
    """
    if not isinstance(textes, list):
        return None, "Ajoute les textes de statut un par un."
    if len(textes) > MAX_TEXTES:
        return None, f"{MAX_TEXTES} textes de présence maximum."
    resultat = []
    for entree in textes:
        if isinstance(entree, str):
            entree = {"type": "playing", "texte": entree}
        if not isinstance(entree, dict):
            return None, "Chaque texte de statut doit être écrit simplement."
        inconnus = set(entree) - {"type", "texte"}
        if inconnus:
            return None, ("Un texte de statut ne contient qu'un type "
                          "d'activité et le texte à afficher.")
        type_activite = entree.get("type", "playing")
        if type_activite not in TYPES_ACTIVITE:
            return None, ("Choisis le type d'activité dans la liste : "
                          "joue à, regarde, écoute ou en compétition.")
        texte = entree.get("texte")
        if not isinstance(texte, str):
            return None, "Écris le texte de statut à afficher."
        texte = " ".join(texte.split())
        if not 1 <= len(texte) <= MAX_LONGUEUR:
            return None, (f"Chaque texte doit faire entre 1 et "
                          f"{MAX_LONGUEUR} caractères.")
        for placeholder in _PLACEHOLDER.findall(texte):
            if placeholder not in PLACEHOLDERS:
                return None, ("Dans un texte de statut, seuls "
                              "{serveurs} et {monnaie} sont remplacés "
                              "automatiquement.")
        if "{" in _PLACEHOLDER.sub("", texte) or \
                "}" in _PLACEHOLDER.sub("", texte):
            return None, "Vérifie les accolades du texte de statut."
        resultat.append({"type": type_activite, "texte": texte})
    return resultat, None


def charger_textes():
    """Textes personnalisés stockés, [] si aucun (rotation par défaut)."""
    data = charger_json(_PATH, {})
    if not isinstance(data, (dict, list)):
        return []
    textes = data.get("textes") if isinstance(data, dict) else data
    valides, erreur = valider_textes(textes if isinstance(textes, list)
                                     else [])
    return [] if erreur else valides


def enregistrer_textes(textes):
    """Valide puis écrit database/presence.json (atomique).

    Liste vide = retour à la rotation par défaut. Lève ValueError si
    invalide. Retourne la liste normalisée.
    """
    valides, erreur = valider_textes(textes)
    if erreur:
        raise ValueError(erreur)
    with _LOCK:
        ecrire_json(_PATH, {"textes": valides}, indent=4)
    return valides


def est_serveur_historique(guild_id):
    """True si guild_id est le serveur historique (GUILD_ID).

    Sans GUILD_ID (dev local), aucun serveur n'est historique : la
    présence reste en rotation par défaut / variables d'environnement.
    """
    home = os.environ.get("GUILD_ID")
    return bool(home) and guild_id is not None and str(guild_id) == str(home)
