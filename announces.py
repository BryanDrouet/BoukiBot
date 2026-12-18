"""Annonces staff de BoukiBot : départ, retour, maintenance.

Même logique qu'avant (rôle gérant requis, salon d'annonces et ping
configurés par serveur via /config serveur), présentation harmonisée.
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
    """Publie l'annonce dans le salon configuré, avec le ping du rôle."""
    channel = bot.get_channel(cfg["salon_annonces"])
    if channel is None:
        logger.info("Salon d'annonces introuvable pour ce serveur (voir /config serveur).")
        return False
    await channel.send(f"-# <@&{cfg['role_ping_annonces']}>")
    await channel.send(embed=embed)
    logger.info(journal)
    log = bot.get_channel(cfg["salon_logs"])
    if log is not None:
        await publier_log(bot, log,
                          [creer_embed("info", titre="📣 Annonce",
                                       description=journal)],
                          "Annonce", journal,
                          journaliser=logger.info)
    return True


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
