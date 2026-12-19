import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import logs_persistants as lp
from presentation import creer_embed


def _salon(salon_id=999):
    salon = MagicMock()
    salon.id = salon_id
    message = MagicMock()
    message.id = 4242
    message.edit = AsyncMock()
    salon.send = AsyncMock(return_value=message)
    salon.fetch_message = AsyncMock(return_value=message)
    return salon, message


class TestLogsPersistants(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ,
                              {"BOUKIBOT_DATA_DIR": self.tmp.name})
        self.env.start()
        self.bot = MagicMock()
        self.bot.user.id = 111

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _publier(self, salon, titre="Démarrage"):
        return asyncio.run(lp.publier_log(
            self.bot, salon,
            [creer_embed("succes", titre="En ligne")], titre,
            journaliser=lambda *_: None))

    def test_premier_envoi_puis_edition(self):
        salon, message = _salon()
        self._publier(salon)
        salon.send.assert_awaited_once()
        self._publier(salon, "Annonce")
        salon.send.assert_awaited_once()  # pas de nouveau message
        message.edit.assert_awaited_once()
        etat = lp.charger_etat()
        self.assertEqual(etat["999"]["message_id"], 4242)
        self.assertEqual(len(etat["999"]["evenements"]), 2)

    def test_message_supprime_recree(self):
        salon, _ = _salon()
        self._publier(salon)
        salon.fetch_message = AsyncMock(side_effect=discord.NotFound(
            MagicMock(status=404), "inconnu"))
        self._publier(salon)
        self.assertEqual(salon.send.await_count, 2)

    def test_permissions_sans_crash(self):
        salon, _ = _salon()
        salon.send = AsyncMock(side_effect=discord.Forbidden(
            MagicMock(status=403), "interdit"))
        self.assertIsNone(self._publier(salon))

    def test_purge_initiale_boukistan(self):
        salon, _ = _salon(lp.SALON_LOGS_BOUKISTAN)
        ancien = MagicMock()
        ancien.author.id = 111
        ancien.delete = AsyncMock()
        autre = MagicMock()
        autre.author.id = 222
        autre.delete = AsyncMock()

        async def historique(limit=None):
            yield ancien
            yield autre
        salon.history = historique
        self._publier(salon)
        ancien.delete.assert_awaited_once()
        autre.delete.assert_not_awaited()
        self.assertTrue(lp.charger_etat()
                        [str(lp.SALON_LOGS_BOUKISTAN)]["purge_faite"])
        # Deuxième fois : plus de purge, simple édition.
        self._publier(salon)
        ancien.delete.assert_awaited_once()

    def test_historique_sans_doublon_ni_signature(self):
        # Le détail du dernier événement est déjà en première page :
        # l'historique ne le répète pas, les anciens le gardent.
        # Footer de pagination seule, titre sans double emoji.
        salon, message = _salon()
        asyncio.run(lp.publier_log(
            self.bot, salon,
            [creer_embed("succes", titre="En ligne",
                         description="19 commandes")],
            "Démarrage", "19 commandes • 3 serveur(s)",
            journaliser=lambda *_: None))
        vue = salon.send.call_args.kwargs["view"]
        resume, historique = vue.pages
        self.assertEqual(resume.footer.text, "Page 1/2")
        self.assertEqual(historique.footer.text, "Page 2/2")
        self.assertEqual(historique.title, "🗂️ Historique des logs")
        self.assertIn("**Démarrage**", historique.description)
        self.assertNotIn("19 commandes", historique.description)
        self.assertRegex(historique.description, r"^<t:\d+:R> ")
        # Événement suivant : le détail du démarrage réapparaît,
        # celui de l'annonce (première page) reste masqué.
        asyncio.run(lp.publier_log(
            self.bot, salon,
            [creer_embed("info", titre="📣 Annonce",
                         description="Début de la maintenance.")],
            "Annonce", "Début de la maintenance.",
            journaliser=lambda *_: None))
        vue = message.edit.call_args.kwargs["view"]
        historique = vue.pages[-1]
        self.assertIn("**Démarrage** — 19 commandes",
                      historique.description)
        self.assertNotIn("Début de la maintenance.",
                         historique.description)

    def test_bouton_rafraichir_regenere(self):
        salon, message = _salon()
        compteur = {"n": 0}
        def regenerer():
            compteur["n"] += 1
            return [creer_embed("succes", titre=f"En ligne {compteur['n']}")]
        asyncio.run(lp.publier_log(
            self.bot, salon, regenerer(), "Démarrage",
            journaliser=lambda *_: None, regenerer=regenerer))
        vue = salon.send.call_args.kwargs["view"]
        labels = [c.label for c in vue.children]
        self.assertIn("🔄 Rafraîchir", labels)
        interaction = MagicMock()
        interaction.response.edit_message = AsyncMock()
        asyncio.run(vue.bouton_rafraichir.callback(interaction))
        self.assertEqual(compteur["n"], 2)
        self.assertIn("En ligne 2", vue.pages[0].title)
        interaction.response.edit_message.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

