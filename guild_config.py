"""Configuration par serveur (multi-serveurs).

Chaque serveur Discord a sa propre configuration dans
database/guild_configs.json (volume persistant, survit aux
redéploiements). Deux modes :

- « rp » : l'âme historique du Boukistan (République, Bouken, phrases
  RP). C'est le mode par défaut du serveur historique (GUILD_ID).
- « generique » : pour tout serveur qui n'est ni RP ni micronation.
  Footer au nom du serveur, monnaie et phrases neutres. C'est le mode
  par défaut des autres serveurs.

Un administrateur règle tout avec /config serveur et /config modules,
ou depuis le dashboard web (admin.boukibot.example.com) si activé.
"""
import copy
import json
import os
import re
import tempfile
import threading

from i18n import LANGUES, LOCALES_DISCORD
from config import (
    Gerant, Mafieux, Banque, JOs, BOT_PREFIX, monnaie, nom_monnaie,
    channelBot, log_channel, TARGET_CHANNEL_ID, ping_annonces_bot,
    emoji_worked, emoji_error,
)

_BASE = os.path.dirname(os.path.abspath(__file__))
from chemins_donnees import chemin_donnees as _chemin_donnees
_PATH = _chemin_donnees("guild_configs.json")
_LEGACY_PATH = os.path.join(_BASE, "guild_configs.json")
_LOCK = threading.Lock()

MODES = ("rp", "generique")

# Modules activables/désactivables par serveur. Le cœur économique
# (banque, travail, aventure, classement) n'est pas désactivable.
MODULES_DEFAUT = {
    "crime": True,      # crime, rob, slut
    "jeux": True,       # blackjack, roulette
    "boutique": True,   # catalogue, acheter, inventaire, utiliser, donner
    "salaires": True,   # récolter, rôles à salaire
    "posts": True,      # /post publier/modifier/supprimer
}

DEFAULTS = {
    "mode": "generique",
    # "" = automatique : locale Discord de l'utilisateur, sinon français.
    # Sinon un code i18n (fr, en, es, de, pt, it, nl, pl, ru, ja, ko,
    # zh, ar) imposé à tout le serveur. Voir /config langue.
    "langue": "",
    "nom_serveur": "",
    "modules": dict(MODULES_DEFAUT),
    "prefix": BOT_PREFIX,
    "role_gerant": Gerant,
    "role_mafieux": Mafieux,
    "role_banque": Banque,
    "role_jos": JOs,
    "salon_annonces": channelBot,
    "salon_logs": log_channel,
    "salon_posts": TARGET_CHANNEL_ID,
    "role_ping_annonces": ping_annonces_bot,
    "monnaie": monnaie,
    "nom_monnaie": nom_monnaie,
    "nom_monnaie_pluriel": "",
    "emoji_worked": emoji_worked,
    "emoji_error": emoji_error,
}


def _load_all():
    # Migration : ancien emplacement à la racine (volume /app) lu en repli
    chemin = _PATH if os.path.exists(_PATH) else _LEGACY_PATH
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _mode_par_defaut(guild_id):
    """RP pour le serveur historique, générique pour les autres.

    Sans GUILD_ID dans l'environnement (dev local), on garde le RP :
    c'est le comportement historique du bot.
    """
    home = os.environ.get("GUILD_ID")
    if not home or guild_id is None or str(guild_id) == str(home):
        return "rp"
    return "generique"


def get_config(guild_id):
    """Config du serveur, complétée par les valeurs par défaut."""
    cfg = copy.deepcopy(DEFAULTS)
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
            if isinstance(defaut, str) and not isinstance(valeur, str):
                continue
            if isinstance(defaut, int) and not isinstance(valeur, int):
                continue
            cfg[cle] = valeur
        if isinstance(modules, dict):
            cfg["modules"].update(
                {k: bool(v) for k, v in modules.items()
                 if k in MODULES_DEFAUT})
    if cfg.get("mode") not in MODES:
        cfg["mode"] = _mode_par_defaut(guild_id)
    if cfg.get("langue") not in LANGUES and cfg.get("langue") != "":
        cfg["langue"] = ""  # valeur stockée invalide : retour à l'auto
    return cfg


def module_actif(cfg, module):
    """Le module est-il activé sur ce serveur ? (défaut : oui)"""
    return bool((cfg or {}).get("modules", {}).get(module, True))


def set_config(guild_id, **updates):
    """Met à jour la config d'un serveur (écriture atomique).

    « modules » se fusionne clé par clé, « mode » est validé.
    """
    updates = {k: v for k, v in updates.items()
               if v is not None and k in DEFAULTS}
    if "mode" in updates and updates["mode"] not in MODES:
        raise ValueError(f"mode inconnu : {updates['mode']!r} "
                         f"(attendu : {' ou '.join(MODES)})")
    if "langue" in updates:
        valeur, erreur = valider_langue(updates["langue"])
        if erreur:
            raise ValueError(erreur)
        updates["langue"] = valeur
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
            valeur, erreur = valider_emoji_monnaie(updates[champ])
            if erreur:
                raise ValueError(erreur.replace(
                    "de la monnaie", "succès/erreur"))
            updates[champ] = valeur
    with _LOCK:
        data = _load_all()
        entry = data.get(str(guild_id), {})
        modules = updates.pop("modules", None)
        entry.update(updates)
        if isinstance(modules, dict):
            actuels = dict(entry.get("modules", {}))
            actuels.update({k: bool(v) for k, v in modules.items()
                            if k in MODULES_DEFAUT})
            entry["modules"] = actuels
        data[str(guild_id)] = entry
        os.makedirs(os.path.dirname(_PATH), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(_PATH),
                                   prefix=".guildcfg-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, _PATH)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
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
        return None, f"Le {champ} doit être un texte."
    valeur = " ".join(valeur.split())
    if not 1 <= len(valeur) <= 30:
        return None, f"Le {champ} doit faire entre 1 et 30 caractères."
    if any(c in valeur for c in "<>@#`\n\r"):
        return None, f"Le {champ} ne doit contenir ni mention ni balise."
    return valeur, None


def valider_emoji_monnaie(valeur):
    """(emoji nettoyé, erreur|None) : unicode ou <:nom:id> / <a:nom:id>."""
    if not isinstance(valeur, str):
        return None, "L'emoji de la monnaie doit être un texte."
    valeur = valeur.strip()
    if _EMOJI_PERSONNALISE.match(valeur) or _EMOJI_UNICODE.match(valeur):
        return valeur, None
    return None, ("L'emoji de la monnaie doit être un emoji unicode "
                  "(ex. 🪙) ou un emoji personnalisé Discord "
                  "(ex. <:Piece:123456789012345678>).")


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
        return None, "Précise au moins un élément : nom, emoji ou pluriel."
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
        return None, "La langue doit être un texte."
    valeur = valeur.strip().replace("_", "-")
    if valeur in ("", "auto"):
        return "", None
    if valeur in LANGUES:
        return valeur, None
    if valeur in LOCALES_DISCORD:
        return LOCALES_DISCORD[valeur], None
    return None, (f"Langue inconnue : {valeur!r} (attendu : auto ou "
                  f"{', '.join(LANGUES)}).")
