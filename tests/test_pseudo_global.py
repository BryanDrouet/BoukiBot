"""Pseudo Discord global partout, jamais le pseudo de serveur (nick)."""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d
from presentation import pseudo_discord


def membre(nick="PseudoServeur", global_name="PseudoGlobal",
           name="pseudo_compte"):
    # display_name d'un Member discord.py = nick si présent.
    return SimpleNamespace(nick=nick, global_name=global_name, name=name,
                           display_name=nick or global_name or name)


class TestPseudoGlobal(unittest.TestCase):
    def test_global_name_prioritaire_sur_nick(self):
        self.assertEqual(pseudo_discord(membre()), "PseudoGlobal")
        self.assertEqual(d._pseudo_discord_global(membre()), "PseudoGlobal")

    def test_repli_username_sans_global_name(self):
        m = membre(global_name=None)
        self.assertEqual(pseudo_discord(m), "pseudo_compte")
        self.assertEqual(d._pseudo_discord_global(m), "pseudo_compte")

    def test_jamais_le_nick(self):
        m = membre(global_name=None, name=None)
        self.assertIsNone(pseudo_discord(m))
        self.assertEqual(pseudo_discord(m, "Inconnu"), "Inconnu")
        self.assertIsNone(d._pseudo_discord_global(m))

    def test_user_sans_nick(self):
        u = SimpleNamespace(global_name=None, name="compte",
                            display_name="compte")
        self.assertEqual(pseudo_discord(u), "compte")
        self.assertIsNone(pseudo_discord(None))

    def test_sources_sans_display_name_serveur(self):
        racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for fichier in ("main.py", "bank_commands.py",
                        os.path.join("database", "__init__.py")):
            if not os.path.exists(os.path.join(racine, fichier)):
                continue  # fichier absent de l'arbre public
            with open(os.path.join(racine, fichier),
                      encoding="utf-8") as flux:
                source = flux.read()
            self.assertNotIn(".display_name", source.replace(
                "item_display_name", ""), fichier)
        with open(os.path.join(racine, "dashboard.py"),
                  encoding="utf-8") as flux:
            source = flux.read()
        # display_name seulement dans le helper, gardé par l'absence de nick.
        self.assertEqual(source.count('getattr(membre, "display_name"'), 1)
        self.assertIn('getattr(membre, "nick", None) is None', source)


if __name__ == "__main__":
    unittest.main()
