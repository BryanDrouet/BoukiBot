"""Fondu de débordement : bord transparent quand ça dépasse."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

ZONES = (".liste-repli", ".rail", ".onglets", ".selecteur-liste",
         ".liste-options", ".panneau-emojis", ".selecteur-boite",
         ".tableau-conteneur", "#liste-items", "#liste-salaires")


class TestFonduDebordement(unittest.TestCase):
    def test_composant_css_unique(self):
        for css in (d._CSS, d._CSS_PUBLIC, d._CSS_LEGAL):
            self.assertIn(".fondu-debordement", css)
            self.assertIn("mask-image:", css)
            self.assertIn("mask-composite:intersect", css)
            for bord in ("haut", "bas", "gauche", "droite"):
                self.assertIn(f".fondu-debordement.fondu-{bord}", css)
        # Sans JS aucun masque ne cache le contenu : les variables
        # partent à 0, le fondu n'existe que classe posée par le JS.
        self.assertIn("--f-haut:0px; --f-bas:0px;", d._CSS_BASE)
        # Mode couleurs forcées : pas de masque.
        self.assertIn("@media (forced-colors: active)", d._CSS_BASE)

    def test_js_partage_toutes_zones(self):
        # Le JS partagé est chargé sur public, statut, légal, admin.
        self.assertIn("window.BoukiFondu", d._JS_LANGUE)
        for zone in ZONES:
            self.assertIn(zone, d._JS_LANGUE)
        # Fondu seulement s'il reste du contenu de ce côté.
        self.assertIn("resteBas > MARGE", d._JS_LANGUE)
        self.assertIn('addEventListener("scroll"', d._JS_LANGUE)
        self.assertIn("MutationObserver", d._JS_LANGUE)
        self.assertIn("ResizeObserver", d._JS_LANGUE)

    def test_listes_boutique_salaires_plafonnees(self):
        self.assertIn("#liste-items, #liste-salaires { max-height:22rem; "
                      "overflow-y:auto;", d._CSS)

    def test_scrollbars_conservees(self):
        self.assertIn("scrollbar-width:thin", d._CSS_BASE)
        self.assertIn("scrollbar-gutter:stable", d._CSS_BASE)


if __name__ == "__main__":
    unittest.main()
