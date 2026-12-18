"""Sync slash globale uniquement (bug doublons autocomplétion)."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from synchronisation import compter_endpoints, synchroniser_commandes

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def faux_arbre(sync_guild_erreur=False):
    tree = MagicMock()
    appels = []
    tree.clear_commands = MagicMock(
        side_effect=lambda guild=None: appels.append(("clear", guild)))
    async def sync(guild=None):
        appels.append(("sync", guild))
        if guild is not None and sync_guild_erreur:
            raise RuntimeError("guild indisponible")
        return ["globale"] if guild is None else []
    tree.sync = AsyncMock(side_effect=sync)
    return tree, appels


class TestSynchronisation(unittest.IsolatedAsyncioTestCase):
    async def test_purge_guild_puis_sync_globale(self):
        tree, appels = faux_arbre()
        guild = object()
        resultat = await synchroniser_commandes(tree, guild=guild)
        self.assertEqual(resultat, ["globale"])
        self.assertEqual(appels,
                         [("clear", guild), ("sync", guild), ("sync", None)])

    async def test_sans_guild_sync_globale_seule(self):
        tree, appels = faux_arbre()
        await synchroniser_commandes(tree)
        self.assertEqual(appels, [("sync", None)])

    async def test_echec_purge_ne_bloque_pas(self):
        tree, appels = faux_arbre(sync_guild_erreur=True)
        messages = []
        resultat = await synchroniser_commandes(
            tree, guild=object(), journaliser=messages.append)
        self.assertEqual(resultat, ["globale"])
        self.assertEqual(appels[-1], ("sync", None))
        self.assertTrue(messages)

    async def test_idempotent(self):
        tree, appels = faux_arbre()
        guild = object()
        await synchroniser_commandes(tree, guild=guild)
        await synchroniser_commandes(tree, guild=guild)
        self.assertEqual(appels.count(("clear", guild)), 2)

    def test_compter_endpoints(self):
        commandes = [SimpleNamespace(commands=[]),
                     SimpleNamespace(commands=[1, 2, 3]),
                     SimpleNamespace()]
        self.assertEqual(compter_endpoints(commandes), 5)
        self.assertEqual(compter_endpoints([]), 0)
        self.assertEqual(compter_endpoints(None), 0)

    def test_main_sans_copie_guild(self):
        with open(os.path.join(RACINE, "main.py"), encoding="utf-8") as f:
            code = f.read()
        self.assertNotIn("copy_global_to", code)
        self.assertIn("synchroniser_commandes(", code)


if __name__ == "__main__":
    unittest.main()
