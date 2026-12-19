"""Gestion d'erreurs globale : aucune commande ne plante en silence.

Vérifie le filet de sécurité de main.executer_commande (message clair
à l'utilisateur, jamais de traceback affiché), le timeout des
assistants guidés, et la validation des montants/modes invalides.
"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("BOT_TOKEN", "test")
# main.py lance bot.run à l'import : on le neutralise avant import.
import discord
from discord.ext.commands import AutoShardedBot
with patch.object(AutoShardedBot, "run", lambda self, *a, **k: None):
    import main


class FauxSalon:
    def __init__(self, echoue=False):
        self.envois = []
        self.echoue = echoue

    async def send(self, contenu=None, **kwargs):
        if self.echoue:
            raise discord.HTTPException(
                SimpleNamespace(status=403, reason="Forbidden"),
                "Missing Permissions")
        self.envois.append(contenu)
        return SimpleNamespace(id=1)


def faux_message(salon):
    return SimpleNamespace(
        author=SimpleNamespace(id=123, bot=False), channel=salon,
        guild=SimpleNamespace(id=222, name="Alpha"), content="")


class TestFiletErreurs(unittest.IsolatedAsyncioTestCase):
    async def test_exception_logique_message_clair(self):
        salon = FauxSalon()
        with patch.object(main, "_executer_commande_impl",
                          side_effect=RuntimeError("boom secret")):
            await main.executer_commande(
                ["work"], ["work", "none", "none", "none"],
                faux_message(salon))
        self.assertEqual(len(salon.envois), 1)
        self.assertNotIn("boom", salon.envois[0])
        self.assertNotIn("Traceback", salon.envois[0])

    async def test_erreur_discord_absorbee_sans_boucle(self):
        salon = FauxSalon(echoue=True)
        erreur = discord.HTTPException(
            SimpleNamespace(status=429, reason="Too Many Requests"),
            "rate limited")
        with patch.object(main, "_executer_commande_impl",
                          side_effect=erreur):
            # Ne doit pas lever, ni tenter un renvoi en boucle.
            await main.executer_commande(
                ["work"], ["work", "none", "none", "none"],
                faux_message(salon))
        self.assertEqual(salon.envois, [])

    async def test_message_erreur_impossible_a_envoyer(self):
        salon = FauxSalon(echoue=True)
        with patch.object(main, "_executer_commande_impl",
                          side_effect=ValueError("montant invalide")):
            await main.executer_commande(
                ["work"], ["work", "none", "none", "none"],
                faux_message(salon))  # ne lève pas
        self.assertEqual(salon.envois, [])

    async def test_assistant_timeout_annule(self):
        message = faux_message(FauxSalon())
        with patch.object(main.bot, "wait_for",
                          side_effect=asyncio.TimeoutError):
            self.assertEqual(await main.get_user_input(message), "cancel")


class TestValidations(unittest.TestCase):
    def test_mode_invalide(self):
        import guild_config as g
        for valeur in ("micronation", "", None, 42, "RP "):
            mode, erreur = g.valider_mode(valeur)
            if valeur == "RP ":
                self.assertEqual(mode, "rp")
            else:
                self.assertIsNone(mode, valeur)
                self.assertTrue(erreur)

    def test_normaliser_mode_anciennes_valeurs(self):
        import guild_config as g
        with patch.dict(os.environ, {"GUILD_ID": "111"}):
            self.assertEqual(g.normaliser_mode("generique", 222), "normal")
            self.assertEqual(g.normaliser_mode("rp", 222), "rp")
            self.assertEqual(g.normaliser_mode("nimporte", 111), "rp")
            self.assertEqual(g.normaliser_mode(None, 222), "normal")
            self.assertEqual(g.normaliser_mode(42, 222), "normal")


if __name__ == "__main__":
    unittest.main()
