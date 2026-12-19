"""Purge des comptes des membres partis, partagée bot et dashboard.

Un compte n'est « parti » que si son identifiant stocké est reconnu
(pseudonyme RGPD ``u_…`` ou ID Discord brut, ancien format) et absent
de l'ensemble des membres présents. Tout compte au format inconnu est
conservé : en cas de doute, on ne supprime jamais.

La preuve que la liste des membres est complète (``cache_complet``)
reste à la charge de l'appelant, qui seul peut demander le chunk
Discord : sans ``member_count`` atteint, aucune purge.
"""
import re

import anonymisation

_RE_ID_DISCORD = re.compile(r"^\d{5,20}$")


def cle_stockee(valeur):
    """Identifiant stocké reconnu, en str, ou None si format inconnu."""
    if isinstance(valeur, bool):
        return None
    if isinstance(valeur, int):
        valeur = str(valeur)
    if not isinstance(valeur, str):
        return None
    valeur = valeur.strip()
    if anonymisation.est_pseudonyme(valeur) or _RE_ID_DISCORD.match(valeur):
        return valeur
    return None


def cles_membres(membres):
    """Clés reconnues des membres présents : pseudonymes et IDs bruts."""
    cles = set()
    for membre in membres or []:
        identifiant = getattr(membre, "id", None)
        if identifiant is None:
            continue
        cles.add(anonymisation.pseudonyme(identifiant))
        cles.add(str(identifiant))
    return cles


def cache_complet(nb_en_cache, member_count):
    """True seulement si le cache prouve la liste complète des membres.

    ``member_count`` inconnu = aucune preuve, donc False. Marge de 2
    pour les départs pendant le chunk sur les gros serveurs (comme
    l'historique de clean-leaderboard) ; sur un petit serveur, exiger
    le compte exact : une marge y couvrirait une part trop grande des
    membres et pourrait faire supprimer des présents.
    """
    if not isinstance(member_count, int) or isinstance(member_count, bool):
        return False
    if member_count < 0 or nb_en_cache < 0:
        return False
    seuil = member_count - 2 if member_count > 20 else member_count
    return nb_en_cache >= seuil


def _est_parti(compte, cles_presentes):
    if not isinstance(compte, dict):
        return False
    cle = cle_stockee(compte.get("user_id"))
    return cle is not None and cle not in cles_presentes


def compter_partis(content, cles_presentes):
    """Nombre de comptes partis, sans rien modifier."""
    userdata = content.get("userdata") if isinstance(content, dict) else None
    if not isinstance(userdata, list):
        return 0
    return sum(1 for compte in userdata
               if _est_parti(compte, cles_presentes))


def purger(content, cles_presentes):
    """Supprime les comptes partis de ``content`` (modifié sur place).

    Nettoie aussi leurs références ``income_roles[].last_single_called``
    (clé stockée et pseudonyme, les deux formats possibles).
    Retourne (supprimés, comptes restants).
    """
    userdata = content.get("userdata")
    if not isinstance(userdata, list):
        return 0, 0
    partis = [compte for compte in userdata
              if _est_parti(compte, cles_presentes)]
    if not partis:
        return 0, len(userdata)
    cles_parties = set()
    for compte in partis:
        cle = cle_stockee(compte.get("user_id"))
        cles_parties.add(cle)
        # Ancien format ID brut : la référence salaire est au
        # pseudonyme ; format pseudonyme : le double calcul est
        # inoffensif (clé absente).
        cles_parties.add(anonymisation.pseudonyme(cle))
    content["userdata"] = [compte for compte in userdata
                           if not _est_parti(compte, cles_presentes)]
    income_roles = content.get("income_roles")
    if isinstance(income_roles, list):
        for role in income_roles:
            if not isinstance(role, dict):
                continue
            appels = role.get("last_single_called")
            if isinstance(appels, dict):
                for cle in cles_parties:
                    appels.pop(cle, None)
    return len(partis), len(content["userdata"])
