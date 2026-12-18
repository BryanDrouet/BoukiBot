"""Pseudonymisation des données stockées et rédaction des logs (RGPD).

Art. 4.5, 25 et 32 du RGPD : les identifiants Discord des utilisateurs
ne sont plus stockés en clair dans les bases d'économie, les soldes
vendeurs ni les journaux. À la place, un pseudonyme déterministe :

    u_<32 premiers hex de HMAC-SHA256(secret, "user:" + id_discord)>

Le même utilisateur donne toujours le même pseudonyme (les recherches
du bot fonctionnent par pseudonyme calculé), mais le pseudonyme seul
ne permet pas de retrouver l'ID Discord sans le secret.

Secret, par ordre de préférence :
1. DATA_PSEUDONYM_SECRET (recommandé, dédié, à créer dans ton hébergeur) ;
2. SESSION_SECRET (déjà présent pour le dashboard) ;
3. BOT_TOKEN (dernier repli : ATTENTION, régénérer le token du bot
   changerait alors tous les pseudonymes et orphelinerait les données ;
   définir DATA_PSEUDONYM_SECRET avant toute rotation).

Changer de secret après la migration rend les anciennes données
inaccessibles par les commandes (elles ne sont pas perdues, mais plus
retrouvables) : ne jamais changer DATA_PSEUDONYM_SECRET une fois posé.

Ce qui reste en clair, parce que nécessaire au fonctionnement et sans
identification directe d'une personne : IDs de serveurs, salons et
rôles (pseudonymes techniques Discord), réglages, montants, items.
Les pseudos/avatars ne sont jamais stockés durablement : ils sont
récupérés à la volée via l'API Discord quand on les affiche.
"""
import hashlib
import hmac
import logging
import os
import re
import traceback

_PREFIXE = "u_"
_RE_PSEUDONYME = re.compile(r"^u_[0-9a-f]{32}$")
# ID Discord plausible : 17 à 20 chiffres (snowflake).
_RE_ID_DISCORD = re.compile(r"\b\d{17,20}\b")
_RE_MENTION = re.compile(r"<@!?(\d{17,20})>")
# Secrets à ne jamais laisser dans un log : token Discord (3 segments),
# en-têtes d'autorisation, valeurs des variables sensibles connues.
_RE_TOKEN_DISCORD = re.compile(
    r"\b[\w-]{24,}\.[\w-]{6,}\.[\w-]{27,}\b")
_RE_AUTORISATION = re.compile(
    r"(?i)\b(Bearer|Bot|Token|Basic)\s+[\w.\-+/=]{8,}")
_NOMS_SECRETS = ("BOT_TOKEN", "DISCORD_CLIENT_SECRET", "SESSION_SECRET",
                 "DATA_PSEUDONYM_SECRET")


def _rediger_secrets(texte, env=None):
    source = os.environ if env is None else env
    for nom in _NOMS_SECRETS:
        valeur = source.get(nom)
        if valeur and len(valeur) >= 8:
            texte = texte.replace(valeur, "[secret rédigé]")
    texte = _RE_TOKEN_DISCORD.sub("[token rédigé]", texte)
    texte = _RE_AUTORISATION.sub(r"\1 [secret rédigé]", texte)
    texte = re.sub(r"(?i)([?&](?:code|token|access_token)=)[^&\s]+",
                   r"\1[secret rédigé]", texte)
    return texte


def _secret(env=None):
    env = os.environ if env is None else env
    for nom in ("DATA_PSEUDONYM_SECRET", "SESSION_SECRET", "BOT_TOKEN"):
        valeur = env.get(nom)
        if valeur:
            return valeur.encode("utf-8")
    # Dernier recours (dev local sans aucune variable) : secret fixe de
    # développement, documenté, jamais utilisé en production où
    # BOT_TOKEN est toujours présent.
    return b"boukibot-dev-pseudonym-secret"


def est_pseudonyme(valeur):
    return isinstance(valeur, str) and bool(_RE_PSEUDONYME.match(valeur))


def pseudonyme(user_id, env=None):
    """Pseudonyme stable d'un ID Discord (ou lui-même si déjà pseudonyme)."""
    texte = str(user_id).strip()
    if est_pseudonyme(texte):
        return texte
    digest = hmac.new(_secret(env), f"user:{texte}".encode("utf-8"),
                      hashlib.sha256).hexdigest()
    return _PREFIXE + digest[:32]


def pseudonyme_court(user_id, env=None):
    """Forme courte pour les logs : u_ + 8 hex, non réversible."""
    return pseudonyme(user_id, env)[:10]


def rediger_texte(texte, env=None):
    """Remplace mentions et IDs Discord d'un texte par des pseudonymes.

    Les mentions de rôles (<@&id>) et de salons (<#id>) sont conservées :
    ce ne sont pas des personnes. Tout ID de 17-20 chiffres isolé est
    remplacé par son pseudonyme court.
    """
    if not isinstance(texte, str):
        texte = str(texte)
    texte = _rediger_secrets(texte, env)

    def _mention(match):
        return "@" + pseudonyme_court(match.group(1), env)

    texte = _RE_MENTION.sub(_mention, texte)
    # Mentions salon/rôle mises de côté : ce ne sont pas des personnes.
    preserves = []

    def _garder(match):
        preserves.append(match.group(0))
        return f"\x00{len(preserves) - 1}\x00"

    texte = re.sub(r"<[#@]&?\d{17,20}>", _garder, texte)
    texte = _RE_ID_DISCORD.sub(
        lambda m: pseudonyme_court(m.group(0), env), texte)
    for i, original in enumerate(preserves):
        texte = texte.replace(f"\x00{i}\x00", original)
    return texte


class FiltreAnonymisation(logging.Filter):
    """Filtre de logging : rédige IDs et mentions de chaque message."""

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:
            return True
        redige = rediger_texte(message)
        if redige != message:
            record.msg = redige
            record.args = ()
        if record.exc_info and record.exc_info[0] is not None:
            # Le formateur rendrait le traceback APRÈS ce filtre, donc
            # non rédigé : on le formate ici, on le rédige (IDs,
            # mentions, secrets), et on retire exc_info pour qu'il ne
            # soit pas rendu une seconde fois en clair.
            try:
                brut = "".join(traceback.format_exception(
                    *record.exc_info))
            except Exception:
                brut = ""
            record.exc_text = rediger_texte(brut.rstrip("\n")) \
                if brut else record.exc_text
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = rediger_texte(record.exc_text)
        if getattr(record, "stack_info", None):
            record.stack_info = rediger_texte(record.stack_info)
        return True


def installer_filtre_logs(*loggers):
    """Ajoute le filtre d'anonymisation aux loggers donnés (idempotent)."""
    for logger in loggers:
        if not any(isinstance(f, FiltreAnonymisation)
                   for f in logger.filters):
            logger.addFilter(FiltreAnonymisation())
        for handler in logger.handlers:
            if not any(isinstance(f, FiltreAnonymisation)
                       for f in handler.filters):
                handler.addFilter(FiltreAnonymisation())
