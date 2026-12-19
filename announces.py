"""Annonces staff de BoukiBot : départ, retour, maintenance, libre.

Même logique qu'avant (rôle gérant requis, salon d'annonces et ping
configurés par serveur via /config serveur), présentation harmonisée.
L'annonce libre (/annonce libre) reprend le titre + message
personnalisés de l'ancien onglet Annonce du dashboard : tout se fait
dans Discord, sans site.
"""
import discord

from config import *
from guild_config import get_config
from presentation import creer_embed, embed_erreur, set_contexte_serveur
from logs_persistants import publier_log


async def send_error(channel):
    await channel.send(embed=embed_erreur(
        "Erreur interne : réessaie dans un instant, et si ça persiste, "
        "demande de l'aide à un membre du staff."))


async def handle_command(command, user, username, user_pfp, staff_request,
                         channel, bot, logger, guild_id=None, locale=None):
    cfg = get_config(guild_id)
    # Langue du serveur, sinon locale Discord de l'auteur de la commande.
    set_contexte_serveur(cfg, locale=locale)
    handlers = {
        "start": handle_start,
        "stop": handle_stop,
        "maintenance": handle_maintenance,
        "post": handle_post,
    }
    handler = handlers.get(command)
    if handler is not None:
        await handler(user, username, user_pfp, staff_request, channel,
                      bot, logger, cfg)


async def _annoncer(cfg, bot, logger, embed, journal):
    """Publie l'annonce dans le salon configuré, avec le ping du rôle.

    Sans rôle pingé configuré, aucun ping n'est envoyé (jamais de
    mention cassée « <@&> »). Le texte de l'embed ne peut pinger
    personne : seul le rôle configuré est mentionné, à part.
    """
    def _salon(valeur):
        # ID stocké en int (slash) ou en chaîne (dashboard) : les deux.
        texte = str(valeur or "").strip()
        return bot.get_channel(int(texte)) if texte.isdigit() else None

    channel = _salon(cfg.get("salon_annonces"))
    if channel is None:
        logger.info("Salon d'annonces introuvable pour ce serveur (voir /config serveur).")
        return False
    role_ping = str(cfg.get("role_ping_annonces") or "").strip()
    if role_ping:
        await channel.send(f"-# <@&{role_ping}>")
    await channel.send(embed=embed,
                       allowed_mentions=discord.AllowedMentions.none())
    logger.info(journal)
    log = _salon(cfg.get("salon_logs"))
    if log is not None:
        await publier_log(bot, log,
                          [creer_embed("info", titre="📣 Annonce",
                                       description=journal)],
                          "Annonce", journal,
                          journaliser=logger.info)
    return True


# Limites de l'annonce libre : mêmes bornes que l'ancien formulaire
# du dashboard (titre d'embed Discord : 256 ; message : 4 000).
TITRE_ANNONCE_MAX = 256
MESSAGE_ANNONCE_MAX = 4000


def valider_annonce_libre(titre, message):
    """(titre, message, code_erreur|None), textes nettoyés.

    Codes : « titre » ou « message » — l'appelant les traduit en
    langage grand public dans la langue du serveur.
    """
    titre = titre.strip() if isinstance(titre, str) else ""
    message = message.strip() if isinstance(message, str) else ""
    if not 1 <= len(titre) <= TITRE_ANNONCE_MAX:
        return None, None, "titre"
    if not 1 <= len(message) <= MESSAGE_ANNONCE_MAX:
        return None, None, "message"
    return titre, message, None


async def publier_annonce_libre(cfg, bot, logger, titre, message):
    """Publie une annonce libre dans le salon d'annonces du serveur.

    Retourne (True, salon_id) ou (False, code_erreur) avec les codes
    « titre », « message », « salon_absent », « envoi_refuse ».
    La permission (gérant/admin) est vérifiée par l'appelant, comme
    pour l'ancien dashboard.
    """
    titre, message, erreur = valider_annonce_libre(titre, message)
    if erreur:
        return False, erreur
    salon_id = str(cfg.get("salon_annonces") or "").strip()
    if not salon_id:
        return False, "salon_absent"
    if salon_id.isdigit():
        cfg = dict(cfg, salon_annonces=int(salon_id))
    embed = creer_embed("annonce", titre=titre, description=message)
    try:
        publie = await _annoncer(cfg, bot, logger, embed,
                                 "Annonce libre publiée.")
    except discord.HTTPException:
        return False, "envoi_refuse"
    if not publie:
        return False, "salon_absent"
    return True, salon_id

def _salon_annonces(cfg, bot):
    salon_id = str(cfg.get("salon_annonces") or "").strip()
    if not salon_id.isdigit():
        return None, None
    return bot.get_channel(int(salon_id)), salon_id


def extraire_annonce(message, bot):
    """Dict d'une annonce publiée par le bot, sinon None.

    Seuls les messages du bot portant un embed titre + description
    comptent : les pings et messages des membres sont ignorés.
    """
    auteur_id = getattr(getattr(message, "author", None), "id", None)
    bot_id = getattr(getattr(bot, "user", None), "id", None)
    if bot_id is not None and auteur_id != bot_id:
        return None
    embeds = getattr(message, "embeds", None) or []
    if not embeds:
        return None
    embed = embeds[0]
    titre = str(getattr(embed, "title", "") or "").strip()
    texte = str(getattr(embed, "description", "") or "").strip()
    if not titre or not texte:
        return None
    date = getattr(message, "created_at", None)
    return {"id": str(message.id), "titre": titre, "message": texte,
            "date": date.isoformat() if date else None}


async def lister_annonces(cfg, bot, limite=100):
    """(annonces|None, code_erreur|None), plus récentes d'abord."""
    channel, _salon_id = _salon_annonces(cfg, bot)
    if channel is None:
        return None, "salon_absent"
    annonces = []
    try:
        async for message in channel.history(limit=limite):
            annonce = extraire_annonce(message, bot)
            if annonce:
                annonces.append(annonce)
    except discord.HTTPException:
        return None, "lecture_refusee"
    return annonces, None


async def _message_annonce(cfg, bot, message_id):
    channel, _salon_id = _salon_annonces(cfg, bot)
    if channel is None:
        return None, None, "salon_absent"
    if not str(message_id).isdigit():
        return None, None, "introuvable"
    try:
        message = await channel.fetch_message(int(message_id))
    except discord.NotFound:
        return None, None, "introuvable"
    except discord.HTTPException:
        return None, None, "lecture_refusee"
    annonce = extraire_annonce(message, bot)
    if annonce is None:
        return None, None, "introuvable"
    return message, annonce, None


async def modifier_annonce(cfg, bot, logger, message_id, titre, texte):
    titre, texte, erreur = valider_annonce_libre(titre, texte)
    if erreur:
        return False, erreur
    message, _annonce, erreur = await _message_annonce(cfg, bot, message_id)
    if erreur:
        return False, erreur
    embed = creer_embed("annonce", titre=titre, description=texte)
    try:
        await message.edit(embed=embed)
    except discord.HTTPException:
        return False, "envoi_refuse"
    logger.info("Annonce modifiée.")
    return True, str(message.id)


async def supprimer_annonce(cfg, bot, logger, message_id):
    message, _annonce, erreur = await _message_annonce(cfg, bot, message_id)
    if erreur:
        return False, erreur
    try:
        await message.delete()
    except discord.HTTPException:
        return False, "envoi_refuse"
    logger.info("Annonce supprimée.")
    return True, str(message.id)


async def dupliquer_annonce(cfg, bot, logger, message_id):
    """Republie l'annonce à l'identique, sans nouveau ping."""
    channel, salon_id = _salon_annonces(cfg, bot)
    if channel is None:
        return False, "salon_absent"
    _message, annonce, erreur = await _message_annonce(cfg, bot, message_id)
    if erreur:
        return False, erreur
    embed = creer_embed("annonce", titre=annonce["titre"],
                        description=annonce["message"])
    try:
        copie = await channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        return False, "envoi_refuse"
    logger.info("Annonce dupliquée.")
    return True, str(getattr(copie, "id", salon_id))


async def handle_start(user, username, user_pfp, staff_request, channel,
                       bot, logger, cfg=None):
    cfg = cfg or get_config(None)
    if cfg["role_gerant"] not in staff_request:
        await send_permission_error(username, user_pfp, channel,
                                    cfg["role_gerant"])
        return
    try:
        embed = creer_embed(
            "annonce", titre=f"🔴 {nom_bot} part temporairement",
            description="Vos Bouken sont en sécurité à la banque. "
                        "Je reviens vite !")
        await _annoncer(cfg, bot, logger, embed, "Début de la maintenance.")
    except Exception as e:
        logger.info(e)
        await send_error(channel)


async def handle_stop(user, username, user_pfp, staff_request, channel,
                      bot, logger, cfg=None):
    cfg = cfg or get_config(None)
    if cfg["role_gerant"] not in staff_request:
        await send_permission_error(username, user_pfp, channel,
                                    cfg["role_gerant"])
        return
    try:
        embed = creer_embed(
            "succes", titre=f"🟢 {nom_bot} est de retour",
            description="Économie, banque et jeux sont de nouveau "
                        "ouverts.")
        await _annoncer(cfg, bot, logger, embed, "Fin de la maintenance.")
    except Exception as e:
        logger.info(e)
        await send_error(channel)


async def handle_maintenance(user, username, user_pfp, staff_request,
                             channel, bot, logger, cfg=None):
    cfg = cfg or get_config(None)
    if cfg["role_gerant"] not in staff_request:
        await send_permission_error(username, user_pfp, channel,
                                    cfg["role_gerant"])
        return
    try:
        embed = creer_embed(
            "annonce", titre=f"🛠️ Maintenance de {nom_bot}",
            description="Reviens ici dans quelque temps…")
        await _annoncer(cfg, bot, logger, embed, "Annonce de la maintenance.")
    except Exception as e:
        logger.info(e)
        await send_error(channel)


async def handle_post(user, username, user_pfp, staff_request, channel,
                      bot, logger, cfg=None):
    cfg = cfg or get_config(None)
    if cfg["role_gerant"] not in staff_request:
        await send_permission_error(username, user_pfp, channel,
                                    cfg["role_gerant"])
        return
    try:
        embed = creer_embed(
            "annonce", titre="🔴 Mise en arrêt temporaire",
            description="Le bot et le site web s'éteindront aujourd'hui "
                        "vers 17 h pour se rallumer samedi vers 12 h "
                        "environ, je m'en excuse d'avance.")
        await _annoncer(cfg, bot, logger, embed, "Message posté.")
    except Exception as e:
        logger.info(e)
        await send_error(channel)


async def send_permission_error(username, user_pfp, channel, role_name=None):
    embed = creer_embed(
        "staff", titre="Accès réservé",
        description=f"🔒 Cette commande nécessite le rôle "
                    f"**{role_name or Gerant}**. Si tu penses que c'est "
                    "une erreur, demande à un membre du staff.",
        auteur=username, avatar=user_pfp)
    await channel.send(embed=embed)
