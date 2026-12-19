"""Annonces staff : permission, publication, salon introuvable.

Zone critique sans couverture directe avant l'audit des tests :
un non-gérant ne doit rien publier, un gérant publie ping + embed
dans le salon configuré, un salon absent échoue proprement.
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import announces

CFG = {"role_gerant": "Gérant", "salon_annonces": 111,
       "role_ping_annonces": 222, "salon_logs": 333}


class TestAnnonces(unittest.IsolatedAsyncioTestCase):
    async def test_non_gerant_ne_publie_rien(self):
        salon = SimpleNamespace(send=AsyncMock())
        bot = MagicMock()
        await announces.handle_start(
            None, "Pierre", None, ["Membre"], salon, bot,
            MagicMock(), cfg=dict(CFG))
        bot.get_channel.assert_not_called()
        salon.send.assert_awaited_once()
        embed = salon.send.await_args.kwargs["embed"]
        self.assertIn("Accès réservé", embed.title)

    async def test_gerant_publie_ping_et_embed(self):
        salon_annonces = SimpleNamespace(send=AsyncMock())
        bot = MagicMock()
        bot.get_channel.side_effect = (
            lambda identifiant: salon_annonces
            if identifiant == 111 else None)
        with patch.object(announces, "publier_log",
                          new=AsyncMock()) as journal:
            await announces.handle_stop(
                None, "Pierre", None, ["Gérant"],
                SimpleNamespace(send=AsyncMock()), bot,
                MagicMock(), cfg=dict(CFG))
        self.assertEqual(salon_annonces.send.await_count, 2)
        premier = salon_annonces.send.await_args_list[0]
        self.assertIn("<@&222>", premier.args[0])
        second = salon_annonces.send.await_args_list[1]
        self.assertIn("est de retour", second.kwargs["embed"].title)
        journal.assert_not_awaited()  # pas de salon logs configuré ici

    async def test_salon_annonces_introuvable(self):
        bot = MagicMock()
        bot.get_channel.return_value = None
        logger = MagicMock()
        resultat = await announces._annoncer(
            dict(CFG), bot, logger, MagicMock(), "Journal")
        self.assertFalse(resultat)
        logger.info.assert_called_once()


if __name__ == "__main__":
    unittest.main()
