"""Emojis dynamiques via API Discord et menus harmonisés."""
import asyncio
import unittest
from types import SimpleNamespace as NS

import dashboard as d


class TestEmojisMenus(unittest.TestCase):
    def test_emojis_api_prioritaires_sur_cache(self):
        guild = NS(id=1, roles=[], channels=[], me=None,
                   emojis=[NS(id=111111111111111111, name="Cache",
                              animated=False)])
        api = [NS(id=222222222222222222, name="Direct", animated=True)]
        structure = d.structure_serveur(None, guild, api)
        self.assertEqual([e["name"] for e in structure["emojis"]],
                         ["Direct"])
        self.assertIn(".gif", structure["emojis"][0]["url"])

    def test_api_structure_fetch_emojis(self):
        self.assertIn("fetch_emojis", d.api_structure.__code__.co_consts)
        self.assertIn("chargerStructure()", d._JS)

    def test_menus_un_seul_ouvert_et_hauteurs(self):
        self.assertIn("bouki:menu-ouvert", d._JS)
        self.assertIn("bouki:menu-ouvert", d._JS_LANGUE)
        self.assertIn("--menu-hauteur", d._CSS_BASE)
        self.assertIn("z-index:var(--menu-z)", d._CSS_BASE)
        self.assertIn(".vers-haut", d._CSS_BASE)
        self.assertIn("position:fixed", d._CSS_BASE)


if __name__ == "__main__":
    unittest.main()
