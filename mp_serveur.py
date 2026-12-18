"""Commandes en message privé, rattachées à un serveur en mode normal.

En mode « normal », les membres peuvent faire leurs commandes
d'économie personnelle en MP au bot. Comme plusieurs serveurs
utilisent le bot, chaque utilisateur choisit son serveur MP avec
/serveur choisir : le choix est mémorisé par pseudonyme (RGPD, même
pseudonymisation que les bases d'économie, aucun ID Discord en
clair) dans mp_serveurs.json du dossier de données, permissions 600,
écriture atomique.

En mode « rp », aucune commande économie en MP : refus clair, sans
révéler de données. Le mode et l'appartenance au serveur sont
revérifiés à chaque commande MP (un serveur passé en RP ou quitté
entre-temps bloque immédiatement, sans effet).

Commandes éligibles en MP (économie personnelle et lecture, aucun
effet sur les autres membres ni sur le serveur) : help, work,
adventure, crime, slut, blackjack, roulette, leaderboard, banque
(solde, déposer, retirer, stats), boutique (catalogue, acheter,
utiliser, inventaire), salaire (récolter, rôles). /ping et /statuts
sont globaux et marchent partout. /donnees exporter/supprimer en MP
agissent sur le serveur choisi (même choix, mêmes refus RP).

Restent serveur uniquement : admin, config, annonce, post,
personnaliser, aperçu, test, et les commandes visant un autre
membre (rob, banque donner, boutique donner, inventaire/solde d'un
autre membre) : en MP, Discord ne résout pas les membres du serveur,
et l'effet sur autrui doit rester visible sur le serveur.
"""
import json
import os
import tempfile
import threading

import anonymisation
from chemins_donnees import chemin_donnees

_LOCK = threading.Lock()

# Noms internes (executer_commande) éligibles en MP.
COMMANDES_MP = frozenset({
    "help", "work", "adventure", "crime", "slut",
    "blackjack", "bj", "roulette", "rl", "leaderboard",
    "balance", "deposit", "withdraw", "stats",
    "catalog", "items", "item-list", "list-items", "shop",
    "buy-item", "get-item", "buy", "use", "use-item", "inventory",
    "collect", "get-salary", "list-roles", "list-income-roles",
    "list-role-income", "list-incomes", "list-role",
})

# Commandes connues mais serveur uniquement (message dédié en MP).
COMMANDES_SERVEUR_UNIQUEMENT = frozenset({
    "rob", "steal", "give", "give-item", "user-inventory",
    "start", "stop", "maintenance", "post",
    "add-money", "remove-money", "remove-money-role", "module",
    "change", "change-currency", "set-income-reset", "update-income",
    "add-income-role", "remove-income-role", "create-item",
    "delete-item", "spawn-item", "remove-user-item",
    "clean-leaderboard", "test",
})


def _chemin():
    return chemin_donnees("mp_serveurs.json")


def _charger():
    try:
        with open(_chemin(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _enregistrer(data):
    chemin = _chemin()
    dossier = os.path.dirname(chemin)
    os.makedirs(dossier, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dossier, prefix=".mp-", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, chemin)
        try:
            os.chmod(chemin, 0o600)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def serveur_choisi(user_id):
    """ID (str) du serveur MP choisi par l'utilisateur, ou None."""
    valeur = _charger().get(anonymisation.pseudonyme(user_id))
    return str(valeur) if valeur else None


def choisir_serveur(user_id, guild_id):
    """Mémorise le choix (clé pseudonymisée, jamais l'ID en clair)."""
    with _LOCK:
        data = _charger()
        data[anonymisation.pseudonyme(user_id)] = str(guild_id)
        _enregistrer(data)


def oublier_serveur(user_id):
    """Efface le choix mémorisé (serveur quitté, passage en RP…)."""
    with _LOCK:
        data = _charger()
        if data.pop(anonymisation.pseudonyme(user_id), None) is not None:
            _enregistrer(data)


def serveurs_communs(bot, user_id):
    """[(guild, member, cfg)] des serveurs où l'utilisateur est membre.

    Revérifie l'appartenance dans le cache des membres à chaque appel.
    """
    from guild_config import get_config
    communs = []
    for guild in getattr(bot, "guilds", []) or []:
        membre = guild.get_member(user_id) if hasattr(
            guild, "get_member") else None
        if membre is not None:
            communs.append((guild, membre, get_config(guild.id)))
    return communs


def serveurs_normaux(bot, user_id):
    """Serveurs communs en mode normal : seuls éligibles au MP."""
    return [(g, m, c) for g, m, c in serveurs_communs(bot, user_id)
            if c.get("mode") == "normal"]


def resoudre_serveur_mp(bot, user_id):
    """Résout le serveur MP effectif. Retourne (guild, member, cfg, etat).

    etat : "ok" (choix valide), "auto" (un seul serveur normal commun,
    sélectionné et mémorisé), "rp" (choix passé en RP, oublié),
    "parti" (plus membre du serveur choisi, oublié),
    "choix_requis" (plusieurs serveurs normaux, aucun choix),
    "aucun" (aucun serveur normal commun).
    En cas d'état != ok/auto, guild/member/cfg valent None, sauf "rp"
    et "parti" où guild est le serveur concerné (pour le message).
    """
    communs = serveurs_communs(bot, user_id)
    normaux = [(g, m, c) for g, m, c in communs
               if c.get("mode") == "normal"]
    choix = serveur_choisi(user_id)
    if choix:
        for guild, membre, cfg in communs:
            if str(guild.id) == choix:
                if cfg.get("mode") == "normal":
                    return guild, membre, cfg, "ok"
                oublier_serveur(user_id)
                return guild, None, cfg, "rp"
        oublier_serveur(user_id)
        guild = bot.get_guild(int(choix)) if choix.isdigit() and hasattr(
            bot, "get_guild") else None
        return guild, None, None, "parti"
    if len(normaux) == 1:
        guild, membre, cfg = normaux[0]
        choisir_serveur(user_id, guild.id)
        return guild, membre, cfg, "auto"
    if normaux:
        return None, None, None, "choix_requis"
    return None, None, None, "aucun"


def etiquette_serveur(guild, guilds=None):
    """Nom du serveur, suffixé des 4 derniers chiffres de l'ID si un
    autre serveur commun porte le même nom (désambiguïsation)."""
    nom = str(getattr(guild, "name", "") or guild.id)
    if guilds:
        homonymes = [g for g in guilds
                     if str(getattr(g, "name", "")) == nom
                     and str(g.id) != str(guild.id)]
        if homonymes:
            return f"{nom} (…{str(guild.id)[-4:]})"
    return nom


def resoudre_cible_mp(bot, user_id, cible):
    """Cible ponctuelle du paramètre serveur d'une commande MP.

    Ne modifie jamais le choix mémorisé. Retourne (guild, member, cfg,
    etat) : "ok", "rp" (serveur RP ciblé explicitement), "invalide"
    (serveur inconnu, supprimé, bot retiré ou utilisateur parti).
    """
    cible = str(cible or "").strip()
    if not cible.isdigit():
        return None, None, None, "invalide"
    for guild, membre, cfg in serveurs_communs(bot, user_id):
        if str(guild.id) == cible:
            if cfg.get("mode") == "normal":
                return guild, membre, cfg, "ok"
            return guild, None, cfg, "rp"
    return None, None, None, "invalide"
