"""Configuration par serveur (multi-serveurs).

Chaque serveur Discord a sa propre configuration dans
database/guild_configs.json (volume persistant, survit aux
redéploiements). Chaque serveur choisit son mode :
« normal » (défaut des nouveaux serveurs : les membres peuvent faire
leurs commandes d'économie en message privé au bot) ou « rp »
(commandes sur le serveur uniquement, MP bloqué ; défaut du serveur
historique). Une ancienne valeur « generique » stockée vaut « normal »,
une ancienne valeur « rp » est préservée. Le footer reste au nom du
serveur dans les deux modes.

Un administrateur règle tout dans Discord, sans site :
/config serveur (dont le nom personnalisé du serveur), /config vider
(rôle, salon ou emoji remis à vide), /config modules et /config langue.
"""
import copy
import json
import os
import re
import tempfile
import threading

from i18n import LANGUES, LOCALES_DISCORD
from json_secours import charger_json, ecrire_json
from config import (
    Gerant, Mafieux, Banque, monnaie, nom_monnaie,
    channelBot, log_channel, TARGET_CHANNEL_ID, ping_annonces_bot,
    emoji_worked, emoji_error,
)

_BASE = os.path.dirname(os.path.abspath(__file__))
from chemins_donnees import chemin_donnees as _chemin_donnees
_PATH = _chemin_donnees("guild_configs.json")
_LEGACY_PATH = os.path.join(_BASE, "guild_configs.json")
_LOCK = threading.Lock()

MODES = ("normal", "rp")

# Modules activables/désactivables par serveur. Le cœur économique
# (banque, travail, aventure, classement) n'est pas désactivable.
MODULES_DEFAUT = {
    "crime": True,      # crime, rob, slut
    "jeux": True,       # blackjack, roulette
    "boutique": True,   # catalogue, acheter, inventaire, utiliser, donner
    "salaires": True,   # récolter, rôles à salaire
    "posts": True,      # /post publier/modifier/supprimer
}

# Défauts d'un nouveau serveur : monnaie Pièce 🪙
# (pluriel automatique), rôles/salons/emojis vides — aux gérants de
# les compléter avec /config serveur, rien n'est pré-rempli avec les
# valeurs du Boukistan.
DEFAULTS = {
    "mode": "normal",
    # "" = automatique : locale Discord de l'utilisateur, sinon français.
    # Sinon un code i18n (fr, en, es, de, pt, it, nl, pl, ru, ja, ko,
    # zh, ar) imposé à tout le serveur. Voir /config langue.
    "langue": "",
    "nom_serveur": "",
    "modules": dict(MODULES_DEFAUT),
    "role_gerant": "",
    "role_mafieux": "",
    "role_banque": "",
    "salon_annonces": "",
    "salon_logs": "",
    "salon_posts": "",
    "role_ping_annonces": "",
    "monnaie": "🪙",
    "nom_monnaie": "Pièce",
    "nom_monnaie_pluriel": "",
    "emoji_worked": "",
    "emoji_error": "",
}

# Serveur historique (GUILD_ID) et contexte sans serveur : les valeurs
# historiques restent le défaut, pour ne rien casser ni perdre.
_DEFAUTS_HISTORIQUE = {
    "role_gerant": Gerant,
    "role_mafieux": Mafieux,
    "role_banque": Banque,
    "salon_annonces": channelBot,
    "salon_logs": log_channel,
    "salon_posts": TARGET_CHANNEL_ID,
    "role_ping_annonces": ping_annonces_bot,
    "monnaie": monnaie,
    "nom_monnaie": nom_monnaie,
    "emoji_worked": emoji_worked,
    "emoji_error": emoji_error,
}


# Champs qu'un administrateur peut remettre à vide avec
# /config vider : rôles, salons, emojis, nom personnalisé du serveur
# et pluriel de la monnaie (retour au pluriel automatique). La
# monnaie elle-même (nom/emoji) garde toujours une valeur.
# clé stockée -> libellé grand public (français, traduit à l'affichage)
CHAMPS_VIDABLES = {
    "role_gerant": "rôle gérant",
    "role_mafieux": "rôle mafieux",
    "role_banque": "rôle banque",
    "role_ping_annonces": "rôle pingé aux annonces",
    "salon_annonces": "salon d'annonces",
    "salon_logs": "salon de logs",
    "salon_posts": "salon des posts",
    "emoji_worked": "emoji de succès",
    "emoji_error": "emoji d'erreur",
    "nom_serveur": "nom personnalisé du serveur",
    "nom_monnaie_pluriel": "pluriel de la monnaie",
}


def valider_nom_serveur(valeur):
    """(nom nettoyé, erreur|None) : 0 à 100 caractères.

    Vide = pas de nom personnalisé, le bot affiche le vrai nom du
    serveur Discord.
    """
    if not isinstance(valeur, str):
        return None, "Écris le nom du serveur en texte."
    valeur = " ".join(valeur.split())
    if len(valeur) > 100:
        return None, "Le nom du serveur doit faire 100 caractères maximum."
    return valeur, None


def vider_champ(guild_id, champ):
    """Remet un champ de config à vide. Retourne la config à jour.

    La valeur vide est persistée telle quelle : elle ne retombe pas
    sur un ancien réglage ni, pour le serveur historique, sur ses
    valeurs par défaut.
    """
    if champ not in CHAMPS_VIDABLES:
        raise ValueError("Choisis un champ dans la liste.")
    return set_config(guild_id, **{champ: ""})


def _est_historique(guild_id):
    home = os.environ.get("GUILD_ID")
    return guild_id is None or (bool(home)
                                and str(guild_id) == str(home))


def _load_all():
    # Migration : ancien emplacement à la racine (volume /app) lu en repli
    chemin = _PATH if os.path.exists(_PATH) else _LEGACY_PATH
    # Corrompu : mis en quarantaine, jamais écrasé silencieusement.
    data = charger_json(chemin, {})
    return data if isinstance(data, dict) else {}


def _mode_par_defaut(guild_id):
    """RP pour le serveur historique, normal pour les autres.

    Sans serveur (MP sans choix) : normal, aucun effet économique.
    """
    if guild_id is not None and _est_historique(guild_id):
        return "rp"
    return "normal"


def normaliser_mode(valeur, guild_id=None):
    """Mode effectif : normal/rp, anciennes valeurs converties.

    « generique » (ancien mode unique) vaut « normal » ; toute valeur
    inconnue retombe sur le défaut du serveur.
    """
    if isinstance(valeur, str):
        valeur = valeur.strip().lower()
        if valeur in MODES:
            return valeur
        if valeur == "generique":
            return "normal"
    return _mode_par_defaut(guild_id)


def nom_role_canonique(nom, noms_roles):
    """Vrai nom du rôle sur le serveur, ou None s'il n'y est pas.

    Tolérant aux écarts d'écriture d'un ancien réglage : double
    espace ou séparateur voisin (•, ・, ·) désigne le même rôle,
    par exemple un nom stocké avec deux espaces.
    La casse reste significative, et une correspondance ambiguë
    (deux rôles qui ne diffèrent que par les espaces) ne tranche pas.
    """
    if nom in noms_roles:
        return nom
    def cle(valeur):
        texte = str(valeur or "")
        for separateur in ("・", "·", "∙", "•"):
            texte = texte.replace(separateur, "•")
        # « GBB・Gérant » et « GBB • Gérant » : même rôle.
        texte = re.sub(r"\s*•\s*", "•", texte)
        return " ".join(texte.split())
    candidats = [n for n in noms_roles if cle(n) == cle(nom)]
    return candidats[0] if len(candidats) == 1 else None


def valider_mode(valeur):
    """(mode nettoyé, erreur|None) pour /config et le dashboard."""
    if isinstance(valeur, str) and valeur.strip().lower() in MODES:
        return valeur.strip().lower(), None
    return None, ("Choisis le mode du serveur : normal (commandes en "
                  "message privé possibles) ou RP (commandes sur le "
                  "serveur uniquement).")


def get_config(guild_id):
    """Config du serveur, complétée par les valeurs par défaut."""
    cfg = copy.deepcopy(DEFAULTS)
    if _est_historique(guild_id):
        cfg.update(copy.deepcopy(_DEFAUTS_HISTORIQUE))
    cfg["mode"] = _mode_par_defaut(guild_id)
    if guild_id is not None:
        stocke = _load_all().get(str(guild_id), {})
        if not isinstance(stocke, dict):
            stocke = {}
        stocke = dict(stocke)
        modules = stocke.pop("modules", None)
        for cle, valeur in stocke.items():
            if cle not in DEFAULTS:
                continue
            defaut = DEFAULTS[cle]
            # Une valeur stockée d'un autre type (ancienne version,
            # édition manuelle) ne doit jamais planter le dashboard
            # ni les commandes : on garde le défaut.
            if cle in ("salon_annonces", "salon_logs", "salon_posts",
                       "role_ping_annonces") and isinstance(valeur, int):
                valeur = str(valeur)  # IDs stockés en int par slash/dashboard
            if isinstance(defaut, str) and not isinstance(valeur, str):
                continue
            if isinstance(defaut, int) and not isinstance(valeur, int):
                continue
            # Monnaie non remplie : le défaut s'applique.
            if cle in ("monnaie", "nom_monnaie") and \
                    isinstance(valeur, str) and not valeur.strip():
                continue
            cfg[cle] = valeur
        if isinstance(modules, dict):
            cfg["modules"].update(
                {k: bool(v) for k, v in modules.items()
                 if k in MODULES_DEFAUT})
    # Anciennes valeurs : « generique » -> normal, « rp » préservé,
    # inconnu -> défaut du serveur. Fichier jamais réécrit à la lecture.
    # Ancien réglage avec un double espace dans un nom de rôle :
    # relu proprement (le fichier n'est réécrit qu'au prochain
    # enregistrement, avec le vrai nom du rôle).
    for cle in ("role_gerant", "role_mafieux", "role_banque"):
        if isinstance(cfg.get(cle), str):
            cfg[cle] = " ".join(cfg[cle].split())
    cfg["mode"] = normaliser_mode(cfg.get("mode"), guild_id)
    if cfg.get("langue") not in LANGUES and cfg.get("langue") != "":
        cfg["langue"] = ""  # valeur stockée invalide : retour à l'auto
    return cfg


def module_actif(cfg, module):
    """Le module est-il activé sur ce serveur ? (défaut : oui)"""
    return bool((cfg or {}).get("modules", {}).get(module, True))


def set_config(guild_id, **updates):
    """Met à jour la config d'un serveur (écriture atomique).

    « modules » se fusionne clé par clé. « mode » doit valoir
    « normal » ou « rp » (ancien « generique » accepté = normal).
    """
    updates = {k: v for k, v in updates.items()
               if v is not None and k in DEFAULTS}
    if "mode" in updates:
        if isinstance(updates["mode"], str) and \
                updates["mode"].strip().lower() == "generique":
            updates["mode"] = "normal"
        else:
            valeur, erreur = valider_mode(updates["mode"])
            if erreur:
                raise ValueError(erreur)
            updates["mode"] = valeur
    if "langue" in updates:
        valeur, erreur = valider_langue(updates["langue"])
        if erreur:
            raise ValueError(erreur)
        updates["langue"] = valeur
    if "nom_serveur" in updates:
        valeur, erreur = valider_nom_serveur(updates["nom_serveur"])
        if erreur:
            raise ValueError(erreur)
        updates["nom_serveur"] = valeur
    monnaie_updates, erreur = valider_monnaie(
        nom=updates.get("nom_monnaie"), emoji=updates.get("monnaie"),
        pluriel=updates.get("nom_monnaie_pluriel"))
    # valider_monnaie refuse un dict vide : normal ici, tout est optionnel.
    if erreur and any(k in updates for k in
                      ("nom_monnaie", "monnaie", "nom_monnaie_pluriel")):
        raise ValueError(erreur)
    if monnaie_updates:
        updates.update(monnaie_updates)
    for champ in ("emoji_worked", "emoji_error"):
        if champ in updates:
            if isinstance(updates[champ], str) and \
                    not updates[champ].strip():
                updates[champ] = ""  # vide par défaut, à compléter
                continue
            valeur, erreur = valider_emoji_monnaie(
                updates[champ],
                "de succès" if champ == "emoji_worked" else "d'erreur")
            if erreur:
                raise ValueError(erreur)
            updates[champ] = valeur
    with _LOCK:
        data = _load_all()
        entry = data.get(str(guild_id), {})
        entry.pop("role_jos", None)  # ancien réglage JOs, supprimé
        modules = updates.pop("modules", None)
        entry.update(updates)
        if isinstance(modules, dict):
            actuels = dict(entry.get("modules", {}))
            actuels.update({k: bool(v) for k, v in modules.items()
                            if k in MODULES_DEFAUT})
            entry["modules"] = actuels
        data[str(guild_id)] = entry
        ecrire_json(_PATH, data, indent=4)
    return get_config(guild_id)


# ---------------------------------------------------------------------------
# Monnaie personnalisable par serveur : nom, pluriel et emoji.
# ---------------------------------------------------------------------------
_EMOJI_PERSONNALISE = re.compile(r"^<a?:[A-Za-z0-9_]{2,32}:[0-9]{5,20}>$")
# Emoji unicode : pictogrammes, symboles, drapeaux, ZWJ et modificateurs.
# Volontairement sans dépendance externe ; un texte libre (« or », « € »)
# n'est pas un emoji et doit être refusé plutôt qu'affiché partout.
_EMOJI_UNICODE = re.compile(
    r"^(?:[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF"
    r"\u2B00-\u2BFF\uFE0F\u200D\U0001F3FB-\U0001F3FF]+|"
    r"[#*0-9]\uFE0F?\u20E3)$")


def valider_nom_monnaie(valeur, champ="nom de la monnaie"):
    """(nom nettoyé, erreur|None) : 1 à 30 caractères, sans mention/lien."""
    if not isinstance(valeur, str):
        return None, f"Écris le {champ} en texte."
    valeur = " ".join(valeur.split())
    if not 1 <= len(valeur) <= 30:
        return None, f"Le {champ} doit faire entre 1 et 30 caractères."
    if any(c in valeur for c in "<>@#`\n\r"):
        return None, (f"Le {champ} ne doit contenir ni @, ni #, "
                      "ni lien.")
    return valeur, None


def valider_emoji_monnaie(valeur, libelle="de la monnaie"):
    """(emoji nettoyé, erreur|None) : unicode ou <:nom:id> / <a:nom:id>.

    ``libelle`` dit de quel emoji on parle dans l'erreur affichée
    (monnaie, succès, erreur), en mots de tous les jours.
    """
    if not isinstance(valeur, str):
        return None, f"Choisis un emoji {libelle}."
    valeur = valeur.strip()
    if _EMOJI_PERSONNALISE.match(valeur) or _EMOJI_UNICODE.match(valeur):
        return valeur, None
    return None, (f"Choisis un vrai emoji {libelle}, par exemple "
                  "🪙, ou un emoji personnalisé du serveur.")


def pluriel_monnaie(cfg):
    """Pluriel configuré, sinon règle simple : +s sauf finales s/x/z."""
    cfg = cfg or {}
    pluriel_brut = cfg.get("nom_monnaie_pluriel")
    pluriel = pluriel_brut.strip() if isinstance(pluriel_brut, str) else ""
    if pluriel:
        return pluriel
    nom_brut = cfg.get("nom_monnaie")
    nom = (nom_brut.strip() if isinstance(nom_brut, str)
           and nom_brut.strip() else nom_monnaie)
    return nom if nom.endswith(("s", "x", "z")) else nom + "s"


def valider_monnaie(nom=None, emoji=None, pluriel=None):
    """Valide un changement partiel. Retourne (updates, erreur|None)."""
    updates = {}
    if nom is not None:
        valeur, erreur = valider_nom_monnaie(nom)
        if erreur:
            return None, erreur
        updates["nom_monnaie"] = valeur
    if pluriel is not None:
        if isinstance(pluriel, str) and not pluriel.strip():
            updates["nom_monnaie_pluriel"] = ""  # retour au pluriel auto
        else:
            valeur, erreur = valider_nom_monnaie(
                pluriel, "pluriel de la monnaie")
            if erreur:
                return None, erreur
            updates["nom_monnaie_pluriel"] = valeur
    if emoji is not None:
        valeur, erreur = valider_emoji_monnaie(emoji)
        if erreur:
            return None, erreur
        updates["monnaie"] = valeur
    if not updates:
        return None, "Précise au moins le nom, l'emoji ou le pluriel de la monnaie."
    return updates, None


def valider_langue(valeur):
    """(code stocké, erreur|None) : ""/« auto » = automatique.

    Accepte un code i18n (fr, en…) ou une locale Discord exacte
    (en-US, pt-BR…), normalisée en code interne. Tout le reste est
    refusé plutôt que silencieusement converti en français.
    """
    if valeur is None:
        return "", None
    if not isinstance(valeur, str):
        return None, "Choisis une langue dans la liste."
    valeur = valeur.strip().replace("_", "-")
    if valeur in ("", "auto"):
        return "", None
    if valeur in LANGUES:
        return valeur, None
    if valeur in LOCALES_DISCORD:
        return LOCALES_DISCORD[valeur], None
    return None, ("Cette langue n'est pas proposée, choisis-en une "
                  "dans la liste ou laisse en automatique.")
