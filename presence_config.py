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
        return None, "Les textes de présence doivent être une liste."
    if len(textes) > MAX_TEXTES:
        return None, f"{MAX_TEXTES} textes de présence maximum."
    resultat = []
    for entree in textes:
        if isinstance(entree, str):
            entree = {"type": "playing", "texte": entree}
        if not isinstance(entree, dict):
            return None, "Chaque texte de présence doit être un objet."
        inconnus = set(entree) - {"type", "texte"}
        if inconnus:
            return None, (f"Champ(s) inconnu(s) : "
                          f"{', '.join(sorted(inconnus))}.")
        type_activite = entree.get("type", "playing")
        if type_activite not in TYPES_ACTIVITE:
            return None, (f"Type d'activité inconnu : {type_activite!r} "
                          f"(attendu : {', '.join(TYPES_ACTIVITE)}).")
        texte = entree.get("texte")
        if not isinstance(texte, str):
            return None, "Chaque texte de présence doit être un texte."
        texte = " ".join(texte.split())
        if not 1 <= len(texte) <= MAX_LONGUEUR:
            return None, (f"Chaque texte doit faire entre 1 et "
                          f"{MAX_LONGUEUR} caractères.")
        for placeholder in _PLACEHOLDER.findall(texte):
            if placeholder not in PLACEHOLDERS:
                return None, (f"Placeholder inconnu : {{{placeholder}}} "
                              f"(autorisés : {{serveurs}}, {{monnaie}}).")
        if "{" in _PLACEHOLDER.sub("", texte) or \
                "}" in _PLACEHOLDER.sub("", texte):
            return None, "Accolade orpheline dans un texte de présence."
        resultat.append({"type": type_activite, "texte": texte})
    return resultat, None


def charger_textes():
    """Textes personnalisés stockés, [] si aucun (rotation par défaut)."""
    try:
        with open(_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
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
        os.makedirs(os.path.dirname(_PATH), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(_PATH),
                                   prefix=".presence-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"textes": valides}, f,
                          ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, _PATH)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return valides


def est_serveur_historique(guild_id):
    """True si guild_id est le serveur historique (GUILD_ID).

    Sans GUILD_ID (dev local), aucun serveur n'est historique : la
    présence reste en rotation par défaut / variables d'environnement.
    """
    home = os.environ.get("GUILD_ID")
    return bool(home) and guild_id is not None and str(guild_id) == str(home)
