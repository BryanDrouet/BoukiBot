"""Logs Discord en édition : un seul message persistant par salon.

Au lieu d'envoyer un nouveau message à chaque événement, le bot
garde un message de log par salon (ID stocké dans les données) et
le modifie. L'historique des derniers événements est conservé dans
le fichier d'état et affiché en page supplémentaire des boutons.

Premier démarrage avec ce système dans le salon logs historique du
Boukistan : purge des anciens messages du bot, puis poste du
message persistant unique. Message supprimé ou salon purgé : le
message est recréé. Permissions insuffisantes : on journalise en
console, jamais de crash.
"""
import asyncio
import json
import os
import tempfile
import time

import discord

from chemins_donnees import chemin_donnees, dossier_donnees
from json_secours import charger_json, ecrire_json
from presentation import (VuePagesLog, creer_embed, texte_localise,
                          tronquer_embed)

SALON_LOGS_BOUKISTAN = int(os.environ.get("CHANNEL_LOGS_ID", "0"))
MAX_EVENEMENTS = 30
_VERROU = asyncio.Lock()


def _chemin_etat():
    return chemin_donnees("logs_persistants.json")


def charger_etat():
    # Corrompu : quarantaine, jamais écrasé silencieusement.
    etat = charger_json(_chemin_etat(), {})
    return etat if isinstance(etat, dict) else {}


def enregistrer_etat(etat):
    ecrire_json(_chemin_etat(), etat, indent=None)


def _page_historique(evenements):
    """Derniers événements, du plus récent au plus ancien.

    Le détail du plus récent est masqué : c'est l'événement affiché
    en première page du message, le répéter ici serait un doublon.
    Il réapparaîtra quand un événement suivant le remplacera.
    """
    lignes = []
    for index, evenement in enumerate(reversed(evenements[-15:])):
        quand = evenement.get("ts")
        prefixe = f"<t:{int(quand)}:R> " if quand else ""
        detail = (evenement.get("detail") or "") if index else ""
        titre = texte_localise(evenement.get("titre") or "Log")
        lignes.append(f"{prefixe}**{titre}**"
                      + (f" — {detail}" if detail else ""))
    return creer_embed(
        "info", titre="🗂️ Historique des logs",
        description="\n".join(lignes)
        or texte_localise("Aucun événement."))


async def _purger_anciens(bot, salon, journaliser):
    """Supprime les anciens messages du bot dans le salon."""
    supprimes = 0
    try:
        async for message in salon.history(limit=None):
            if bot.user is not None and message.author.id == bot.user.id:
                try:
                    await message.delete()
                    supprimes += 1
                except (discord.Forbidden, discord.NotFound,
                        discord.HTTPException):
                    pass
    except (discord.Forbidden, discord.HTTPException) as erreur:
        journaliser(f"Purge des anciens logs impossible : {erreur}")
    if supprimes:
        journaliser(f"Purge salon logs : {supprimes} ancien(s) "
                    "message(s) du bot supprimé(s).")
    return supprimes


async def publier_log(bot, salon, pages, titre, detail="",
                      journaliser=print, regenerer=None):
    """Modifie le message persistant du salon (ou le crée).

    pages : embeds de l'événement courant (pagination existante) ;
    une page Historique est ajoutée. Retourne le message ou None.
    """
    if salon is None:
        return None
    async with _VERROU:
        etat = charger_etat()
        cle = str(salon.id)
        entree = etat.get(cle) or {}
        evenements = list(entree.get("evenements") or [])
        evenements.append({"titre": titre, "detail": detail,
                           "ts": int(time.time())})
        evenements = evenements[-MAX_EVENEMENTS:]

        # Première fois dans le salon historique : on repart propre.
        if cle == str(SALON_LOGS_BOUKISTAN) \
                and not entree.get("purge_faite"):
            await _purger_anciens(bot, salon, journaliser)
            entree["purge_faite"] = True
            entree.pop("message_id", None)

        def _assembler(pages_courantes):
            # evenements inclut l'événement courant ; relire l'état
            # disque ici donnerait un historique en retard d'un
            # événement (il n'est enregistré qu'après l'envoi).
            toutes = list(pages_courantes) + [
                _page_historique(evenements)]
            total = len(toutes)
            for index, embed in enumerate(toutes, start=1):
                # Footer unique de pagination : ni signature (l'auteur
                # du message et les titres la disent déjà), ni date
                # manuelle (horodatage natif de l'embed).
                embed.set_footer(
                    text=texte_localise("Page {x}/{y}", x=index,
                                        y=total),
                    icon_url=embed.footer.icon_url)
                tronquer_embed(embed)
            return toutes

        toutes = _assembler(pages)
        total = len(toutes)
        rafraichir = (lambda: _assembler(regenerer())) \
            if regenerer is not None else None
        vue = VuePagesLog(toutes, timeout=None,
                          rafraichir=rafraichir) \
            if total > 1 or rafraichir else None

        message = None
        message_id = entree.get("message_id")
        if message_id:
            try:
                message = await salon.fetch_message(int(message_id))
                await message.edit(embed=toutes[0], view=vue)
            except discord.NotFound:
                message = None  # supprimé : on recrée ci-dessous
            except (discord.Forbidden, discord.HTTPException) as erreur:
                journaliser(f"Édition du log impossible : {erreur}")
                return None
        if message is None:
            try:
                message = await salon.send(embed=toutes[0], view=vue)
            except (discord.Forbidden, discord.HTTPException) as erreur:
                journaliser(f"Envoi du log impossible : {erreur}")
                return None
        if vue is not None:
            vue.message = message
        entree["message_id"] = message.id
        entree["evenements"] = evenements
        etat[cle] = entree
        try:
            enregistrer_etat(etat)
        except OSError as erreur:
            journaliser(f"État des logs non enregistré : {erreur}")
        return message
