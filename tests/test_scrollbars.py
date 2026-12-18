"""Barres de défilement : invisibles au tactile, fines à la souris."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

ZONES = ("textarea", ".tableau-conteneur",
         ".selecteur-liste", ".liste-options", ".panneau-emojis",
         ".liste-repli", ".onglets-contenu", ".rail-contenu")


class TestScrollbars(unittest.TestCase):
    def test_base_mobile_sans_barres(self):
        for css in (d._CSS, d._CSS_PUBLIC, d._CSS_LEGAL):
            self.assertIn("scrollbar-width:none", css)
            self.assertIn("width:0; height:0; display:none", css)
        for zone in ZONES:
            self.assertIn(zone, d._CSS_BASE)

    def test_desktop_souris_barres_fines_theme(self):
        self.assertIn("@media (hover:hover) and (pointer:fine)",
                      d._CSS_BASE)
        self.assertIn("scrollbar-width:thin", d._CSS_BASE)
        self.assertIn("scrollbar-color:var(--scrollbar-pouce) transparent",
                      d._CSS_BASE)
        self.assertIn("width:var(--scrollbar-epaisseur)", d._CSS_BASE)
        self.assertIn("scrollbar-gutter:stable", d._CSS_BASE)

    def test_arrondis_et_espacements(self):
        # Pouce arrondi détaché des bords, piste arrêtée avant les
        # coins des panneaux, horizontal comme vertical.
        self.assertIn("border:2px solid transparent; "
                      "background-clip:padding-box", d._CSS_BASE)
        self.assertIn("border-radius:var(--rayon-rond); "
                      "min-height:2.5rem", d._CSS_BASE)
        self.assertIn("margin-block:var(--rayon-m)", d._CSS_BASE)
        self.assertIn("margin-inline:var(--rayon-l)", d._CSS_BASE)
        # Barre d'onglets mobile arrondie, rail espacé.
        self.assertIn(".rail-contenu { display:flex; "
                      "flex-direction:row;", d._CSS)
        self.assertIn("overflow-x:auto; overflow-y:hidden;",
                      d._CSS)
        self.assertIn("scroll-padding-inline:var(--espace-3)", d._CSS)
        self.assertIn("scroll-padding-block:var(--espace-3)", d._CSS)

    def test_aucune_barre_fine_permanente(self):
        # Plus de scrollbar-width:thin hors du bloc souris.
        self.assertEqual(d._CSS.count("scrollbar-width:thin"), 1)
        self.assertEqual(d._CSS_PUBLIC.count("scrollbar-width:thin"), 1)


if __name__ == "__main__":
    unittest.main()
