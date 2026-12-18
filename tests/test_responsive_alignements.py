"""Alignements responsive : panneaux pleine largeur, cartes sans icône."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestAlignements(unittest.TestCase):
    def test_panneau_commandes_pleine_largeur(self):
        self.assertIn(".sim-discord { width:100%", d._CSS_PUBLIC)
        self.assertNotIn(".sim-discord { max-width:42rem", d._CSS_PUBLIC)
        self.assertIn(".repli-commandes { width:100%", d._CSS_PUBLIC)

    def test_tableau_shards_pleine_largeur(self):
        self.assertNotIn("border-collapse:collapse; max-width:42rem",
                         d._CSS_PUBLIC)

    def test_cartes_sans_icone_initiales(self):
        self.assertIn("serveur-initiales", d._CSS)
        self.assertEqual(d._JS.count('"serveur-initiales"'), 2)


if __name__ == "__main__":
    unittest.main()
