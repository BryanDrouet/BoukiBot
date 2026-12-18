"""Données personnelles BoukiBot : export, suppression, rétention (RGPD).

Module sans dépendance Discord, importable par le bot (main.py) comme
par le dashboard web. Aucun effet de bord à l'import.

Données concernées :
- économie par serveur : database/database.json pour le serveur
  historique (variable d'environnement GUILD_ID), sinon
  database/guilds/<guild_id>.json ; clé « userdata » (liste d'entrées
  {user_id, cash, bank, items, used_items, last_*}) ;
- soldes vendeurs globaux : database/users.json {user_id: solde} ;
- configuration par serveur : database/guild_configs.json ;
- logs fichier : cache/logs_*.txt (rétention limitée).

Les posts ne sont pas stockés par le bot : ce sont des messages
Discord, ils ne figurent donc ni dans l'export ni dans la suppression.

Toutes les écritures JSON sont atomiques (fichier temporaire dans le
même dossier, fsync, os.replace), comme le reste du projet. Le cache
mémoire de database/__init__.py est invalidé par mtime + taille, il
voit donc ces modifications dès la commande suivante.

base_dir : racine contenant database/ (défaut : dossier de ce module).
Il sert aux tests (dossier temporaire) et au dashboard.
"""
import copy
import glob
import json
import os
import tempfile
import shutil
import threading

import anonymisation
from chemins_donnees import dossier_donnees as _dossier_donnees_env
from datetime import datetime, timedelta, timezone

_BASE_DEFAUT = os.path.dirname(os.path.abspath(__file__))
_LOCK = threading.Lock()

NOTE_POSTS = (
    "Les posts ne sont pas stockés dans la base du bot : ce sont des "
    "messages Discord. Ils ne figurent donc pas dans cet export et ne "
    "sont pas supprimés automatiquement par la suppression des données "
    "du bot."
)


# ---------------------------------------------------------------------------
# Chemins et E/S
# ---------------------------------------------------------------------------

def _racine(base_dir):
    return os.path.abspath(base_dir) if base_dir else _BASE_DEFAUT


def _dossier_donnees(base_dir):
    """Dossier des fichiers de données.

    base_dir explicite (tests) : <base_dir>/database, comme avant.
    Sinon BOUKIBOT_DATA_DIR (volume /app/donnees en production, hors
    du package code database/) ou repli local database/.
    """
    if base_dir:
        return os.path.join(_racine(base_dir), "database")
    return _dossier_donnees_env()


def _id_valide(valeur, champ):
    """Identifiant Discord : chiffres uniquement (anti path traversal)."""
    texte = str(valeur).strip()
    if not texte.isdigit():
        raise ValueError(f"{champ} invalide : {valeur!r}")
    return texte


def _est_serveur_historique(guild_id):
    home = os.environ.get("GUILD_ID")
    return bool(home) and str(guild_id) == str(home)


def _chemin_base_serveur(guild_id, base_dir):
    """Fichier d'économie du serveur (historique ou isolé)."""
    dossier = _dossier_donnees(base_dir)
    if guild_id is None or _est_serveur_historique(guild_id):
        return os.path.join(dossier, "database.json")
    guild_id = _id_valide(guild_id, "guild_id")
    return os.path.join(dossier, "guilds", f"{guild_id}.json")


def _chemins_users(base_dir):
    """database/users.json, plus l'ancien emplacement racine s'il existe."""
    racine = _racine(base_dir)
    chemins = [os.path.join(_dossier_donnees(base_dir), "users.json")]
    ancien = os.path.join(racine, "users.json")
    if os.path.exists(ancien):
        chemins.append(ancien)
    return chemins


def _chemins_configs(base_dir):
    """database/guild_configs.json, plus l'ancien emplacement racine."""
    racine = _racine(base_dir)
    chemins = [os.path.join(_dossier_donnees(base_dir),
                            "guild_configs.json")]
    ancien = os.path.join(racine, "guild_configs.json")
    if os.path.exists(ancien):
        chemins.append(ancien)
    return chemins


def _lire_json(chemin, defaut):
    """JSON du fichier, `defaut` s'il n'existe pas.

    Un fichier corrompu lève ValueError plutôt que d'être écrasé en
    silence : on ne détruit pas une base illisible.
    """
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return copy.deepcopy(defaut)
    except json.JSONDecodeError as erreur:
        raise ValueError(
            f"Fichier JSON illisible, aucune modification : {chemin}"
        ) from erreur


def _ecrire_json_atomique(chemin, donnees):
    dossier = os.path.dirname(chemin) or "."
    os.makedirs(dossier, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dossier, prefix=".rgpd-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(donnees, f, ensure_ascii=False, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, chemin)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _maintenant(maintenant=None):
    """Datetime aware UTC, depuis None, un datetime ou une chaîne ISO."""
    if maintenant is None:
        return datetime.now(timezone.utc)
    if isinstance(maintenant, str):
        maintenant = datetime.fromisoformat(
            maintenant.replace("Z", "+00:00"))
    if maintenant.tzinfo is None:
        maintenant = maintenant.replace(tzinfo=timezone.utc)
    return maintenant.astimezone(timezone.utc)


def _journaliser(base_dir, entree):
    """Ajoute une ligne au journal RGPD (preuve, sans données supprimées)."""
    chemin = os.path.join(
        _dossier_donnees(base_dir), "journal_rgpd.jsonl")
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "a", encoding="utf-8") as f:
        f.write(json.dumps(entree, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _meme_utilisateur(entree, user_id):
    """Vrai si l'entrée appartient à l'utilisateur (pseudonyme ou ancien ID)."""
    if not isinstance(entree, dict):
        return False
    stocke = str(entree.get("user_id"))
    return stocke in (str(user_id), anonymisation.pseudonyme(user_id))


# ---------------------------------------------------------------------------
# Export et suppression (droits d'accès / portabilité / effacement)
# ---------------------------------------------------------------------------

def exporter_donnees(guild_id, user_id, base_dir=None):
    """Export JSON-sérialisable des données d'un utilisateur sur un serveur.

    economie : son entrée userdata sur ce serveur, ou None.
    solde_vendeur : son entrée globale users.json, ou None.
    Les identifiants sont rendus en chaînes (snowflakes Discord).
    """
    user_id = _id_valide(user_id, "user_id")
    if guild_id is not None:
        guild_id = _id_valide(guild_id, "guild_id")
    base = _lire_json(_chemin_base_serveur(guild_id, base_dir), {})
    economie = None
    if isinstance(base, dict):
        for entree in base.get("userdata") or []:
            if _meme_utilisateur(entree, user_id):
                economie = copy.deepcopy(entree)
                break
    solde_vendeur = None
    for chemin in _chemins_users(base_dir):
        users = _lire_json(chemin, {})
        if isinstance(users, dict):
            for cle in (anonymisation.pseudonyme(user_id), user_id):
                if cle in users:
                    solde_vendeur = copy.deepcopy(users[cle])
                    break
        if solde_vendeur is not None:
            break
    return {
        "generated_at": _maintenant().isoformat(),
        "guild_id": guild_id,
        "user_id": user_id,
        "economie": economie,
        "solde_vendeur": solde_vendeur,
        "note": NOTE_POSTS,
    }


def supprimer_donnees(guild_id, user_id, base_dir=None):
    """Supprime les données d'un utilisateur sur un serveur (+ vendeur).

    Retire son entrée userdata du fichier du serveur (et ses traces
    dans income_roles.last_single_called) ainsi que son entrée globale
    users.json. Journalise la suppression avec le pseudonyme HMAC de
    l'identifiant, jamais les données supprimées.
    Retourne {economie_supprimee, solde_vendeur_supprime}.
    """
    user_id = _id_valide(user_id, "user_id")
    if guild_id is not None:
        guild_id = _id_valide(guild_id, "guild_id")
    economie_supprimee = False
    solde_vendeur_supprime = False
    with _LOCK:
        chemin = _chemin_base_serveur(guild_id, base_dir)
        if os.path.exists(chemin):
            base = _lire_json(chemin, {})
            if isinstance(base, dict):
                modifie = False
                userdata = base.get("userdata")
                if isinstance(userdata, list):
                    restants = [e for e in userdata
                                if not _meme_utilisateur(e, user_id)]
                    if len(restants) != len(userdata):
                        base["userdata"] = restants
                        economie_supprimee = True
                        modifie = True
                for role in base.get("income_roles") or []:
                    if isinstance(role, dict):
                        appels = role.get("last_single_called")
                        if isinstance(appels, dict):
                            for cle in (anonymisation.pseudonyme(user_id),
                                        user_id):
                                if cle in appels:
                                    del appels[cle]
                                    modifie = True
                if modifie:
                    _ecrire_json_atomique(chemin, base)
        for chemin_users in _chemins_users(base_dir):
            if not os.path.exists(chemin_users):
                continue
            users = _lire_json(chemin_users, {})
            if isinstance(users, dict):
                for cle in (anonymisation.pseudonyme(user_id), user_id):
                    if cle in users:
                        del users[cle]
                        solde_vendeur_supprime = True
                if solde_vendeur_supprime:
                    _ecrire_json_atomique(chemin_users, users)
        _journaliser(base_dir, {
            "date": _maintenant().isoformat(),
            "guild_id": guild_id,
            "user_pseudonyme": anonymisation.pseudonyme(user_id),
            "action": "suppression",
            "economie_supprimee": economie_supprimee,
            "solde_vendeur_supprime": solde_vendeur_supprime,
        })
    return {
        "economie_supprimee": economie_supprimee,
        "solde_vendeur_supprime": solde_vendeur_supprime,
    }


# ---------------------------------------------------------------------------
# Serveurs quittés : marque de départ puis purge après délai
# ---------------------------------------------------------------------------

def _chemin_serveurs_partis(base_dir):
    return os.path.join(
        _dossier_donnees(base_dir), "serveurs_partis.json")


def marquer_depart_serveur(guild_id, base_dir=None, maintenant=None):
    """Note la date de départ du bot d'un serveur.

    Le serveur historique n'est jamais marqué (donc jamais purgé).
    Un second marquage garde la première date : le délai de purge
    court depuis le vrai départ. Retourne la date ISO retenue, ou
    None pour le serveur historique.
    """
    guild_id = _id_valide(guild_id, "guild_id")
    if _est_serveur_historique(guild_id):
        return None
    with _LOCK:
        chemin = _chemin_serveurs_partis(base_dir)
        marques = _lire_json(chemin, {})
        if not isinstance(marques, dict):
            marques = {}
        if guild_id not in marques:
            marques[guild_id] = _maintenant(maintenant).isoformat()
            _ecrire_json_atomique(chemin, marques)
        return marques[guild_id]


def purger_serveurs_partis(guild_ids_actuels, delai_jours=30,
                           base_dir=None, maintenant=None):
    """Purge les serveurs quittés depuis au moins `delai_jours` jours.

    Pour chaque serveur purgé : suppression de guilds/<id>.json et de
    son entrée guild_configs. Le serveur historique n'est jamais
    purgé. Un serveur où le bot est revenu (présent dans
    guild_ids_actuels) perd sa marque sans purge.
    Retourne la liste des guild_id purgés (chaînes).
    """
    if delai_jours < 0:
        raise ValueError("delai_jours doit être positif ou nul")
    actuels = {str(g) for g in (guild_ids_actuels or [])}
    limite = _maintenant(maintenant) - timedelta(days=delai_jours)
    purges = []
    with _LOCK:
        chemin = _chemin_serveurs_partis(base_dir)
        marques = _lire_json(chemin, {})
        if not isinstance(marques, dict) or not marques:
            return []
        restantes = {}
        for guild_id, date_depart in marques.items():
            guild_id = str(guild_id)
            if guild_id in actuels or _est_serveur_historique(guild_id):
                continue  # revenu (ou historique) : marque retirée
            try:
                depart = _maintenant(date_depart)
            except (TypeError, ValueError):
                restantes[guild_id] = date_depart  # date illisible : on garde
                continue
            if depart > limite:
                restantes[guild_id] = date_depart  # délai non écoulé
                continue
            if not guild_id.isdigit():
                restantes[guild_id] = date_depart  # jamais de chemin douteux
                continue
            fichier = os.path.join(
                _dossier_donnees(base_dir), "guilds",
                f"{guild_id}.json")
            try:
                os.unlink(fichier)
            except FileNotFoundError:
                pass
            for chemin_config in _chemins_configs(base_dir):
                if not os.path.exists(chemin_config):
                    continue
                configs = _lire_json(chemin_config, {})
                if isinstance(configs, dict) and guild_id in configs:
                    del configs[guild_id]
                    _ecrire_json_atomique(chemin_config, configs)
            purges.append(guild_id)
            _journaliser(base_dir, {
                "date": _maintenant(maintenant).isoformat(),
                "guild_id": guild_id,
                "action": "purge_serveur",
            })
        if restantes != marques:
            _ecrire_json_atomique(chemin, restantes)
    return purges


# ---------------------------------------------------------------------------
# Logs fichier : rétention limitée
# ---------------------------------------------------------------------------

def purger_logs_cache(dossier="cache", retention_jours=30,
                      maintenant=None):
    """Supprime cache/logs_*.txt plus vieux que la rétention.

    Retourne le nombre de fichiers supprimés. Le log de la session en
    cours a un mtime récent : il n'est jamais touché.
    """
    if retention_jours < 0:
        raise ValueError("retention_jours doit être positif ou nul")
    limite = (_maintenant(maintenant)
              - timedelta(days=retention_jours)).timestamp()
    supprimes = 0
    for chemin in glob.glob(os.path.join(dossier, "logs_*.txt")):
        try:
            if os.path.isfile(chemin) and os.path.getmtime(chemin) < limite:
                os.unlink(chemin)
                supprimes += 1
        except OSError:
            continue  # fichier verrouillé/disparu : on réessaiera au prochain démarrage
    return supprimes


# ---------------------------------------------------------------------------
# Pseudonymisation des données stockées (migration idempotente)
# ---------------------------------------------------------------------------

def _pseudonymiser_base(base):
    """Pseudonymise en place userdata + income_roles. Retourne le nb de changements."""
    changements = 0
    if not isinstance(base, dict):
        return 0
    for entree in base.get("userdata") or []:
        if isinstance(entree, dict):
            stocke = str(entree.get("user_id", ""))
            if stocke.isdigit():
                entree["user_id"] = anonymisation.pseudonyme(stocke)
                changements += 1
    for role in base.get("income_roles") or []:
        if isinstance(role, dict) and isinstance(
                role.get("last_single_called"), dict):
            appels = role["last_single_called"]
            for cle in list(appels):
                if str(cle).isdigit():
                    appels[anonymisation.pseudonyme(cle)] = appels.pop(cle)
                    changements += 1
    return changements


def _pseudonymiser_users(users):
    changements = 0
    if isinstance(users, dict):
        for cle in list(users):
            if str(cle).isdigit():
                users[anonymisation.pseudonyme(cle)] = users.pop(cle)
                changements += 1
    return changements


def _migrer_fichier(chemin, transform):
    """Sauvegarde puis pseudonymise un fichier JSON si nécessaire.

    La sauvegarde (.avant-pseudonymisation.bak, une seule, jamais
    écrasée) contient les anciens IDs en clair : elle doit être
    supprimée après validation de la migration, et au plus tard par
    la purge à 30 jours (purger_sauvegardes_migration).
    Retourne le nombre de changements (0 = déjà pseudonymisé).
    """
    if not os.path.exists(chemin):
        return 0
    donnees = _lire_json(chemin, {})
    changements = transform(donnees)
    if not changements:
        return 0
    sauvegarde = chemin + ".avant-pseudonymisation.bak"
    if not os.path.exists(sauvegarde):
        shutil.copy2(chemin, sauvegarde)
        try:
            os.chmod(sauvegarde, 0o600)
        except OSError:
            pass
    _ecrire_json_atomique(chemin, donnees)
    return changements


def pseudonymiser_donnees_stockees(base_dir=None):
    """Migration au démarrage : bases économie + soldes vendeurs.

    Idempotente : un second passage ne change rien. Retourne
    {fichier: changements} pour les fichiers modifiés, sans aucune
    donnée personnelle (chemins et compteurs seulement).
    """
    racine = _racine(base_dir)
    dossier = _dossier_donnees(base_dir)
    fichiers = [os.path.join(dossier, "database.json")]
    fichiers += sorted(glob.glob(os.path.join(dossier, "guilds", "*.json")))
    resultat = {}
    with _LOCK:
        for chemin in fichiers:
            n = _migrer_fichier(chemin, _pseudonymiser_base)
            if n:
                resultat[os.path.relpath(chemin, racine)] = n
        for chemin in _chemins_users(base_dir):
            n = _migrer_fichier(chemin, _pseudonymiser_users)
            if n:
                resultat[os.path.relpath(chemin, racine)] = n
        if resultat:
            _journaliser(base_dir, {
                "date": _maintenant().isoformat(),
                "action": "pseudonymisation",
                "fichiers": resultat,
            })
    return resultat


# ---------------------------------------------------------------------------
# Remise à zéro des dettes héritées (migration unique, validée par Bryan)
# ---------------------------------------------------------------------------

MARQUEUR_DETTES = "dettes-remises-a-zero.json"


def _remettre_base_a_zero(base):
    """Cash/banque négatifs -> 0. Retourne le nb de comptes corrigés."""
    comptes = 0
    if not isinstance(base, dict):
        return 0
    for entree in base.get("userdata") or []:
        if not isinstance(entree, dict):
            continue
        corrige = False
        for champ in ("cash", "bank"):
            valeur = entree.get(champ)
            if isinstance(valeur, (int, float)) \
                    and not isinstance(valeur, bool) and valeur < 0:
                entree[champ] = 0
                corrige = True
        if corrige:
            comptes += 1
    return comptes


def _remettre_users_a_zero(users):
    comptes = 0
    if isinstance(users, dict):
        for cle, valeur in users.items():
            if isinstance(valeur, (int, float)) \
                    and not isinstance(valeur, bool) and valeur < 0:
                users[cle] = 0
                comptes += 1
    return comptes


def _migrer_dettes_fichier(chemin, transform):
    """Sauvegarde (jamais écrasée, 600) puis remise à zéro si besoin."""
    if not os.path.exists(chemin):
        return 0
    donnees = _lire_json(chemin, {})
    comptes = transform(donnees)
    if not comptes:
        return 0
    sauvegarde = chemin + ".avant-remise-dettes.bak"
    if not os.path.exists(sauvegarde):
        shutil.copy2(chemin, sauvegarde)
        try:
            os.chmod(sauvegarde, 0o600)
        except OSError:
            pass
    _ecrire_json_atomique(chemin, donnees)
    return comptes


def remettre_dettes_a_zero(base_dir=None):
    """Migration unique : soldes négatifs hérités remis à zéro.

    Les pertes en pourcentage et une double soustraction de l'ancien
    équilibrage ont créé des dettes impossibles à remonter ; Bryan a
    validé leur remise à zéro le 18 décembre 2026. Soldes positifs
    strictement inchangés. Un marqueur dans le dossier de données
    garantit qu'elle n'est jamais rejouée, même si un solde négatif
    réapparaissait plus tard. Retourne {fichier: comptes corrigés},
    sans aucune donnée personnelle.
    """
    racine = _racine(base_dir)
    dossier = _dossier_donnees(base_dir)
    marqueur = os.path.join(dossier, MARQUEUR_DETTES)
    resultat = {}
    with _LOCK:
        if os.path.exists(marqueur):
            return resultat
        fichiers = [os.path.join(dossier, "database.json")]
        fichiers += sorted(glob.glob(
            os.path.join(dossier, "guilds", "*.json")))
        for chemin in fichiers:
            n = _migrer_dettes_fichier(chemin, _remettre_base_a_zero)
            if n:
                resultat[os.path.relpath(chemin, racine)] = n
        for chemin in _chemins_users(base_dir):
            n = _migrer_dettes_fichier(chemin, _remettre_users_a_zero)
            if n:
                resultat[os.path.relpath(chemin, racine)] = n
        os.makedirs(dossier, exist_ok=True)
        _ecrire_json_atomique(marqueur, {
            "date": _maintenant().isoformat(),
            "action": "remise_dettes_a_zero",
            "fichiers": resultat,
            "comptes_corriges": sum(resultat.values()),
        })
        try:
            os.chmod(marqueur, 0o600)
        except OSError:
            pass
        _journaliser(base_dir, {
            "date": _maintenant().isoformat(),
            "action": "remise_dettes_a_zero",
            "fichiers": resultat,
            "comptes_corriges": sum(resultat.values()),
        })
    return resultat


def purger_sauvegardes_migration(base_dir=None, retention_jours=30,
                                 maintenant=None):
    """Supprime les sauvegardes pré-migration (IDs en clair) trop vieilles."""
    racine = _racine(base_dir)
    limite = (_maintenant(maintenant)
              - timedelta(days=retention_jours)).timestamp()
    supprimees = 0
    donnees = _dossier_donnees(base_dir)
    motifs = [os.path.join(donnees, "*.avant-pseudonymisation.bak"),
              os.path.join(donnees, "guilds",
                           "*.avant-pseudonymisation.bak"),
              os.path.join(racine, "*.avant-pseudonymisation.bak"),
              os.path.join(donnees, "*.avant-remise-dettes.bak"),
              os.path.join(donnees, "guilds",
                           "*.avant-remise-dettes.bak"),
              os.path.join(racine, "*.avant-remise-dettes.bak")]
    for motif in motifs:
        for chemin in glob.glob(motif):
            try:
                if os.path.getmtime(chemin) < limite:
                    os.unlink(chemin)
                    supprimees += 1
            except OSError:
                continue
    return supprimees
