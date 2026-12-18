"""État du bot et de ses shards, partagé par /statuts et /statut.

Un shard est une connexion Discord qui gère un sous-ensemble des
serveurs du bot. Discord impose le sharding à partir de 2 500
serveurs ; en dessous, un seul shard suffit. C'est gratuit et
discord.py (AutoShardedBot) choisit seul le nombre de shards selon
la taille du bot : à notre échelle, il y en a un, et le passage à
plusieurs se fera sans changement de code.

Aucune donnée de serveur ni de joueur ici : seulement des compteurs
et des latences agrégés.
"""
import json
import math
import os
import platform
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

# Instant de démarrage du processus (uptime), posé à l'import.
DEMARRE_MONOTONE = time.monotonic()
DEMARRE_UTC = datetime.now(timezone.utc)


def commit_court(env=None):
    source = os.environ if env is None else env
    commit = (source.get("SOURCE_COMMIT")
              or source.get("GIT_COMMIT") or "").strip()
    return commit[:7] if commit else None


def _latence_ms(valeur):
    """Latence discord.py (secondes) -> ms entières, ou None."""
    try:
        secondes = float(valeur)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(secondes) or secondes < 0:
        return None
    return round(secondes * 1000)


def etat_shards(bot):
    """[{id, latence_ms, connecte}] triés par id.

    Repli sur la latence globale si le bot n'expose pas ses shards
    (ancien Bot non shardé, ou bot factice des tests).
    """
    shards = getattr(bot, "shards", None)
    if shards:
        etat = []
        for shard_id in sorted(shards):
            info = shards[shard_id]
            etat.append({
                "id": int(shard_id),
                "latence_ms": _latence_ms(getattr(info, "latency", None)),
                "connecte": not getattr(info, "is_closed", lambda: False)(),
            })
        return etat
    return [{"id": 0,
             "latence_ms": _latence_ms(getattr(bot, "latency", None)),
             "connecte": bool(getattr(bot, "is_ready", lambda: False)())}]


def etat_bot(bot, env=None, maintenant_monotone=None):
    """Résumé d'état sans donnée personnelle, prêt à afficher."""
    pret = bool(getattr(bot, "is_ready", lambda: False)())
    shards = etat_shards(bot)
    connectes = sum(1 for s in shards if s["connecte"])
    if pret and connectes == len(shards):
        etat = "en ligne"
    elif connectes:
        etat = "partiellement en ligne"
    else:
        etat = "démarrage"
    instant = (time.monotonic() if maintenant_monotone is None
               else maintenant_monotone)
    return {
        "etat": etat,
        "pret": pret,
        "serveurs": len(getattr(bot, "guilds", []) or []),
        "shards": shards,
        "nb_shards": len(shards),
        "shards_connectes": connectes,
        "uptime_secondes": max(0, int(instant - DEMARRE_MONOTONE)),
        "demarre_utc": DEMARRE_UTC,
        "commit": commit_court(env),
        "verifie_utc": datetime.now(timezone.utc),
    }


def _memoire_mo():
    """Mémoire résidente max du processus en Mo, ou None.

    resource.getrusage : ru_maxrss en Ko sous Linux, en octets
    sous macOS. Aucune dépendance externe (pas de psutil).
    """
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except Exception:
        return None
    if not rss:
        return None
    octets = rss if platform.system() == "Darwin" else rss * 1024
    return round(octets / (1024 * 1024))


def _hote(url):
    """Hôte d'une URL publique, sans chemin ni identifiant."""
    try:
        return urlparse(url or "").hostname
    except ValueError:
        return None


def infos_debug(bot, dashboard_etat=None, mode=None, env=None):
    """Tout ce qui aide à déboguer un démarrage, sans donnée perso.

    Compteurs agrégés, shards et latences, versions, mémoire,
    état dashboard/site, mode du serveur historique. Aucun nom de
    serveur ou de joueur, aucun secret.
    """
    source = os.environ if env is None else env
    etat = etat_bot(bot, env=env)
    guildes = list(getattr(bot, "guilds", []) or [])
    membres = 0
    salons = 0
    for guilde in guildes:
        compte = getattr(guilde, "member_count", None)
        if compte is None:
            compte = len(getattr(guilde, "members", []) or [])
        membres += compte or 0
        salons += len(getattr(guilde, "channels", []) or [])
    try:
        import discord
        version_discord = discord.__version__
    except Exception:
        version_discord = None
    intents = getattr(bot, "intents", None)
    return {
        **etat,
        "membres": membres,
        "salons": salons,
        "utilisateurs_cache": len(getattr(bot, "users", []) or []),
        "python": platform.python_version(),
        "discord_py": version_discord,
        "plateforme": f"{platform.system()} {platform.machine()}".strip(),
        "pid": os.getpid(),
        "memoire_mo": _memoire_mo(),
        "dashboard": dashboard_etat or "inconnu",
        "site": _hote(source.get("PUBLIC_BASE_URL")),
        "admin": _hote(source.get("DASHBOARD_BASE_URL")),
        "mode": mode,
        "intents_membres": bool(getattr(intents, "members", False)),
        "intents_messages": bool(
            getattr(intents, "message_content", False)),
        "prefixe": getattr(bot, "command_prefix", None)
        if isinstance(getattr(bot, "command_prefix", None), str) else None,
        "executable": os.path.basename(sys.executable or "") or None,
    }


# (jour, heure, minute, seconde) par langue i18n.
_UNITES = {
    "fr": ("j", "h", "min", "s"), "en": ("d", "h", "min", "s"),
    "es": ("d", "h", "min", "s"), "de": ("T", "Std.", "Min.", "s"),
    "pt": ("d", "h", "min", "s"), "it": ("g", "h", "min", "s"),
    "nl": ("d", "u", "min", "s"), "pl": ("d", "godz.", "min", "s"),
    "ru": ("д", "ч", "мин", "с"), "ja": ("日", "時間", "分", "秒"),
    "ko": ("일", "시간", "분", "초"), "zh": ("天", "小时", "分钟", "秒"),
    "ar": ("ي", "س", "د", "ث"),
}


def formater_duree(secondes, langue="fr"):
    """Durée lisible courte : 45 s, 12 min, 3 h 05, 2 j 4 h.

    ``langue`` : code i18n (unités localisées, format inchangé).
    """
    from i18n import normaliser_langue
    u_j, u_h, u_min, u_s = _UNITES.get(normaliser_langue(langue),
                                       _UNITES["fr"])
    secondes = max(0, int(secondes))
    jours, reste = divmod(secondes, 86400)
    heures, reste = divmod(reste, 3600)
    minutes, sec = divmod(reste, 60)
    if jours:
        return f"{jours} {u_j} {heures} {u_h}"
    if heures:
        return f"{heures} {u_h} {minutes:02d}"
    if minutes:
        return f"{minutes} {u_min}"
    return f"{sec} {u_s}"


# --- Historique de latence 24 h (page Statut) -----------------------
# Échantillon toutes les 5 minutes côté bot, fichier JSON dans le
# dossier de données, purge au-delà de 24 h. Aucune donnée perso :
# seulement (instant, latence moyenne des shards connectés en ms).
FENETRE_SECONDES = 24 * 3600


def _chemin_historique(chemin=None):
    if chemin:
        return chemin
    from chemins_donnees import chemin_donnees
    return chemin_donnees("latence_historique.json")


def lire_historique(maintenant=None, chemin=None):
    """Points [{t, ms}] des dernières 24 h, triés, fichier toléré."""
    instant = time.time() if maintenant is None else maintenant
    try:
        with open(_chemin_historique(chemin), encoding="utf-8") as f:
            brut = json.load(f)
    except Exception:
        return []
    points = []
    for entree in brut if isinstance(brut, list) else []:
        try:
            t, ms = float(entree["t"]), float(entree["ms"])
        except Exception:
            continue
        if math.isfinite(t) and math.isfinite(ms) and ms >= 0 \
                and instant - FENETRE_SECONDES <= t <= instant + 300:
            points.append({"t": t, "ms": round(ms)})
    return sorted(points, key=lambda p: p["t"])


def enregistrer_echantillon(bot, maintenant=None, chemin=None):
    """Ajoute la latence moyenne actuelle, purge, écrit atomiquement.

    Renvoie le point ajouté ou None (bot pas prêt / latence inconnue).
    N'échoue jamais : un historique cassé ne doit pas gêner le bot.
    """
    try:
        latences = [s["latence_ms"] for s in etat_shards(bot)
                    if s["connecte"] and s["latence_ms"] is not None]
        if not latences:
            return None
        instant = time.time() if maintenant is None else maintenant
        point = {"t": instant, "ms": round(sum(latences) / len(latences))}
        points = lire_historique(instant, chemin) + [point]
        cible = _chemin_historique(chemin)
        os.makedirs(os.path.dirname(cible) or ".", exist_ok=True)
        temporaire = cible + ".tmp"
        with open(temporaire, "w", encoding="utf-8") as f:
            json.dump(points, f)
        try:
            os.chmod(temporaire, 0o600)
        except OSError:
            pass
        os.replace(temporaire, cible)
        return point
    except Exception:
        return None


def resume_historique(points):
    if not points:
        return None
    valeurs = [p["ms"] for p in points]
    return {"min": min(valeurs), "max": max(valeurs),
            "moy": round(sum(valeurs) / len(valeurs)),
            "nb": len(valeurs)}
