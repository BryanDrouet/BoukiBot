"""Espacements dashboard uniformisés : gouttière, écarts, cartes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestEspacesDashboard(unittest.TestCase):
    def test_echelle_unique(self):
        css = d._CSS_SPECIFIQUE
        self.assertIn("--gouttiere:var(--espace-4); --gap-bloc:var(--espace-4);",
                      css)
        self.assertIn("--padding-carte:var(--espace-4); }", css)
        self.assertIn("--gouttiere:var(--espace-6);", css)
        self.assertIn("--padding-carte:var(--espace-5); }", css)
        self.assertIn(":root { --gap-bloc:var(--espace-5); }", css)

    def test_entete_aligne_sur_contenu(self):
        css = d._CSS_SPECIFIQUE
        self.assertIn("main { padding:var(--gap-bloc) var(--gouttiere)",
                      css)
        self.assertIn(".barre { padding-inline:var(--gouttiere); }", css)
        # Desktop : l'en-tête suit la colonne centrée de 1200 px.
        self.assertIn("calc((100% - var(--largeur-dashboard)) / 2 "
                      "+ var(--gouttiere))", css)

    def test_selection_serveurs_rythme(self):
        css = d._CSS_SPECIFIQUE
        self.assertIn("#vue-serveurs, #vue-dashboard, #vue-compte, "
                      ".panneau, .panneaux {\n  gap:var(--gap-bloc); }",
                      css)
        # « Sans BoukiBot » : séparé du dessus, resserré avec ses cartes.
        self.assertIn("#bloc-sans-bot { display:flex; flex-direction:column;\n"
                      "  gap:var(--espace-3); margin-top:var(--espace-2); }",
                      css)
        self.assertIn(".serveur { padding:var(--padding-carte); }", css)
        self.assertIn(".serveur > span:last-child { gap:var(--espace-1); }",
                      css)
        # Icônes du rail et onglets au même retrait que les cartes.
        self.assertIn(".rail-contenu { padding:var(--espace-2) "
                      "var(--espace-4);", css)
        self.assertIn(".onglets-contenu { padding:var(--espace-2) "
                      "var(--espace-4);", css)

    def test_autres_vues_coherentes(self):
        css = d._CSS_SPECIFIQUE
        self.assertIn(".carte { padding:var(--padding-carte); "
                      "gap:var(--espace-4); }", css)
        self.assertIn("#liste-modules { display:flex; flex-direction:column;\n"
                      "  gap:var(--espace-4); }", css)
        self.assertIn(".module + .module { margin-top:0; }", css)
        self.assertIn(".liste li:first-child { padding-top:0; }", css)
        self.assertIn("th:first-child, td:first-child { padding-left:0; }",
                      css)
        # Connexion : pas de double marge au-dessus de la carte.
        self.assertIn(".centre { margin:0 auto; }", css)
        # Rail desktop centré dans sa colonne, pas collé à gauche.
        self.assertIn("align-items:center; scroll-padding-block:"
                      "var(--espace-3);", css)


if __name__ == "__main__":
    unittest.main()
