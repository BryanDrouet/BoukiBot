"""Réponses slash : attribution visible et réponse toujours garantie.

Problème corrigé (18 décembre 2026) : ``_slash`` différait la
réponse (« X a utilisé /commande »), laissait la logique envoyer
son embed dans le salon, puis **supprimait** le message d'origine.
On perdait donc qui avait lancé la commande.

Nouveau comportement, pour les commandes slash publiques :

- le message d'origine de l'interaction n'est plus supprimé ;
- le premier envoi de la logique devient cette réponse d'origine
  (``edit_original_response``), préfixé de l'attribution
  « 👤 @utilisateur a utilisé `/commande` » ;
- les envois suivants passent en ``followup`` (toujours rattachés
  à l'interaction), avec repli sur un envoi salon classique si le
  token d'interaction a expiré (assistants longs) ou si Discord
  refuse ;
- si la logique n'envoie rien, la réponse d'origine est complétée
  par un accusé ; si elle plante avant tout envoi, l'erreur y est
  affichée avec l'attribution. Dans tous les cas, l'utilisateur
  voit une réponse à sa commande, sans doublon.

Les réponses éphémères (config, données, posts…) ne passent pas
par ici et restent inchangées.

Module sans import discord : duck-typing, testable avec des faux
objets.
"""
import math

# Kwargs d'envoi salon incompatibles avec edit_original_response :
# dans ce cas on édite l'origine avec la seule attribution, puis
# l'envoi part en followup.
_KWARGS_INCOMPATIBLES = frozenset({
    "delete_after", "reference", "mention_author", "nonce",
    "stickers", "poll", "silent", "tts",
})

LIMITE_CONTENU = 2000


def latence_ms(valeur):
    """Latence discord.py (secondes) -> ms entières, ou None.

    ``bot.latency`` vaut NaN tant qu'aucun heartbeat n'a été mesuré
    (démarrage, reconnexion de shard) : ``round(nan * 1000)``
    plantait /ping dans ce cas.
    """
    try:
        secondes = float(valeur)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(secondes) or secondes < 0:
        return None
    return round(secondes * 1000)


def attribution(mention, nom_commande):
    """Ligne d'attribution affichée en tête de la réponse publique."""
    return f"-# 👤 {mention} a utilisé `/{nom_commande}`"


def _avec_attribution(attribution_texte, contenu):
    if contenu:
        return f"{attribution_texte}\n{contenu}"
    return attribution_texte


async def repondre_erreur(interaction, texte, logger=None):
    """Répond une erreur éphémère, quoi qu'il arrive, sans doublon.

    Essaie la voie adaptée (réponse directe ou followup), puis
    l'autre en cas d'échec. Ne lève jamais : un gestionnaire
    d'erreur qui plante laisse l'utilisateur sans aucune réponse.
    """
    routes = []
    try:
        deja_repondu = interaction.response.is_done()
    except Exception:
        deja_repondu = False
    if deja_repondu:
        routes = ["followup", "directe"]
    else:
        routes = ["directe", "followup"]
    for route in routes:
        try:
            if route == "directe":
                await interaction.response.send_message(
                    texte, ephemeral=True)
            else:
                await interaction.followup.send(texte, ephemeral=True)
            return True
        except Exception as erreur:
            if logger is not None:
                logger.info(
                    f"Réponse d'erreur impossible ({route}) : {erreur}")
    return False


class SalonReponseInteraction:
    """Proxy du salon d'interaction qui rattache les envois à la
    réponse d'origine au lieu de poster à côté puis supprimer.

    Tout le reste (id, guild, fetch_message, permissions_for…)
    est délégué au vrai salon.
    """

    def __init__(self, interaction, salon, attribution_texte,
                 logger=None, mentions_autorisees=None):
        object.__setattr__(self, "_interaction", interaction)
        object.__setattr__(self, "_salon", salon)
        object.__setattr__(self, "_attribution", attribution_texte)
        object.__setattr__(self, "_logger", logger)
        object.__setattr__(self, "_mentions", mentions_autorisees)
        object.__setattr__(self, "nb_envois", 0)
        object.__setattr__(self, "_origine_utilisee", False)

    def __getattr__(self, nom):
        return getattr(object.__getattribute__(self, "_salon"), nom)

    def __setattr__(self, nom, valeur):
        if nom.startswith("_") or nom == "nb_envois":
            object.__setattr__(self, nom, valeur)
        else:
            setattr(object.__getattribute__(self, "_salon"),
                    nom, valeur)

    def __eq__(self, autre):
        salon = object.__getattribute__(self, "_salon")
        if isinstance(autre, SalonReponseInteraction):
            autre = object.__getattribute__(autre, "_salon")
        return salon == autre

    def __hash__(self):
        return hash(object.__getattribute__(self, "_salon"))

    @property
    def origine_utilisee(self):
        return self._origine_utilisee

    def _log(self, message):
        if self._logger is not None:
            self._logger.info(message)

    async def _editer_origine(self, contenu, kwargs):
        """Premier envoi -> réponse d'origine. True si réussi."""
        parametres = {"content": contenu}
        if "embed" in kwargs:
            parametres["embeds"] = [kwargs.pop("embed")]
        if "embeds" in kwargs:
            parametres["embeds"] = kwargs.pop("embeds")
        if "view" in kwargs:
            parametres["view"] = kwargs.pop("view")
        pieces = []
        if "file" in kwargs:
            pieces.append(kwargs.pop("file"))
        if "files" in kwargs:
            pieces.extend(kwargs.pop("files"))
        if pieces:
            parametres["attachments"] = pieces
        if "allowed_mentions" in kwargs:
            parametres["allowed_mentions"] = kwargs.pop(
                "allowed_mentions")
        elif self._mentions is not None:
            # La mention d'attribution s'affiche sans pinguer
            # l'utilisateur à chaque commande.
            parametres["allowed_mentions"] = self._mentions
        if kwargs:
            # Kwarg inconnu : on ne risque pas un TypeError, repli.
            return False
        try:
            await self._interaction.edit_original_response(
                **parametres)
        except Exception as erreur:
            self._log(f"Édition de la réponse d'origine "
                      f"impossible : {erreur}")
            return False
        self._origine_utilisee = True
        return True

    async def _envoyer_salon(self, contenu, kwargs):
        return await self._salon.send(contenu, **kwargs)

    async def send(self, contenu=None, **kwargs):
        premier = self.nb_envois == 0
        self.nb_envois += 1
        if premier and not self._origine_utilisee:
            texte = _avec_attribution(self._attribution, contenu)
            compatible = (
                not (_KWARGS_INCOMPATIBLES & kwargs.keys())
                and len(texte) <= LIMITE_CONTENU)
            if compatible and await self._editer_origine(
                    texte, dict(kwargs)):
                try:
                    return await self._interaction.original_response()
                except Exception:
                    return None
            if not self._origine_utilisee:
                # Origine gardée avec la seule attribution, puis
                # l'envoi réel part en followup ci-dessous.
                if await self._editer_origine(self._attribution, {}):
                    pass
                else:
                    # Même l'attribution seule a échoué : envoi
                    # salon classique préfixé, rien n'est perdu.
                    if self._mentions is not None:
                        kwargs.setdefault("allowed_mentions",
                                          self._mentions)
                    return await self._envoyer_salon(texte, kwargs)
            contenu = contenu
        try:
            return await self._interaction.followup.send(
                contenu, wait=True, **kwargs)
        except Exception as erreur:
            self._log(f"Followup impossible, envoi salon : {erreur}")
            return await self._envoyer_salon(contenu, kwargs)

    async def finaliser(self, texte_sans_reponse):
        """Aucun envoi de la logique : compléter l'origine."""
        if self.nb_envois or self._origine_utilisee:
            return
        texte = _avec_attribution(self._attribution,
                                  texte_sans_reponse)
        if await self._editer_origine(texte, {}):
            return
        try:
            await self._interaction.followup.send(
                texte_sans_reponse, ephemeral=True)
        except Exception as erreur:
            self._log(f"Accusé de commande impossible : {erreur}")

    async def signaler_erreur(self, texte_erreur):
        """Exception de la logique : erreur toujours visible.

        Avant tout envoi, elle prend la réponse d'origine avec
        l'attribution ; après un envoi, en éphémère pour ne pas
        écraser la réponse déjà affichée.
        """
        if not self.nb_envois and not self._origine_utilisee:
            texte = _avec_attribution(self._attribution, texte_erreur)
            if await self._editer_origine(texte, {}):
                return
        await repondre_erreur(self._interaction, texte_erreur,
                              logger=self._logger)


async def executer_slash_public(interaction, salon, attribution_texte,
                                fabrique, texte_erreur,
                                texte_sans_reponse, logger=None,
                                mentions_autorisees=None):
    """Exécute la logique d'une slash publique avec garantie.

    ``fabrique`` reçoit le salon proxy et renvoie la coroutine de
    la logique. L'appelant a déjà différé la réponse publique.
    """
    proxy = SalonReponseInteraction(
        interaction, salon, attribution_texte, logger=logger,
        mentions_autorisees=mentions_autorisees)
    try:
        await fabrique(proxy)
    except Exception:
        if logger is not None:
            logger.exception("Erreur pendant une commande slash")
        await proxy.signaler_erreur(texte_erreur)
        return proxy
    await proxy.finaliser(texte_sans_reponse)
    return proxy
