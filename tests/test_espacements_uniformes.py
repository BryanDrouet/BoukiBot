"""Espacements uniformes partout : une gouttière, un écart de bloc,
un padding de carte, en-têtes alignés sur la colonne de contenu,
grilles et tableaux contenus sans débordement."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestVariablesCommunes(unittest.TestCase):
    def test_une_seule_echelle(self):
        # Les trois variables vivent dans la base, partagées par le
        # public, le statut, le légal et le dashboard.
        self.assertIn("--gouttiere:var(--espace-4); "
                      "--gap-bloc:var(--espace-4);", d._CSS_BASE)
        self.assertIn("--padding-carte:var(--espace-4);", d._CSS_BASE)
        self.assertIn(":root { --gouttiere:var(--espace-6);",
                      d._CSS_BASE)
        self.assertIn("--padding-carte:var(--espace-5); }", d._CSS_BASE)

    def test_gouttiere_partout(self):
        # Plus de gouttière de 12 px sur le public/légal contre
        # 16 px sur le dashboard.
        for css in (d._CSS_PUBLIC, d._CSS_LEGAL):
            self.assertIn("var(--gouttiere)", css)
            self.assertNotIn("padding:var(--espace-4) var(--espace-3)",
                             css)
            self.assertNotIn("padding:var(--espace-2) var(--espace-3); }",
                             css)
        self.assertIn("main { padding:var(--gap-bloc) "
                      "var(--gouttiere)", d._CSS_PUBLIC)
        self.assertIn("main { padding:var(--gap-bloc) "
                      "var(--gouttiere)", d._CSS_LEGAL)

    def test_padding_carte_partout(self):
        self.assertIn(".carte { background:var(--panneau);",
                      d._CSS_BASE)
        self.assertIn("padding:var(--padding-carte);", d._CSS_BASE)
        self.assertIn(".hero { padding:var(--padding-carte);",
                      d._CSS_PUBLIC)
        self.assertIn(".section { padding:var(--padding-carte);",
                      d._CSS_PUBLIC)
        self.assertIn("article { background:var(--panneau);",
                      d._CSS_LEGAL)
        self.assertIn("padding:var(--padding-carte); }", d._CSS_LEGAL)


class TestEnTetesAlignes(unittest.TestCase):
    def test_public_aligne_colonne(self):
        # Desktop : le logo tombe sur le bord des cartes, pas à
        # 24 px pendant que le contenu commence à 124 px.
        self.assertIn("calc((100% - var(--largeur)) / 2 "
                      "+ var(--gouttiere))", d._CSS_PUBLIC)

    def test_legal_aligne_article(self):
        self.assertIn("calc((100% - var(--largeur-texte)) / 2)",
                      d._CSS_LEGAL)
        self.assertIn("max-width:calc(var(--largeur-texte) "
                      "+ 2 * var(--gouttiere))", d._CSS_LEGAL)


class TestContenuContenu(unittest.TestCase):
    def test_grilles_minmax_zero(self):
        # Un nom long en nowrap ne doit plus élargir la colonne
        # (cartes « Sans BoukiBot » qui dépassaient à droite).
        self.assertIn(".grille { display:grid; gap:var(--gap-bloc);\n"
                      "  grid-template-columns:minmax(0,1fr); }",
                      d._CSS_BASE)
        self.assertIn(".grille > * { min-width:0; }", d._CSS_BASE)
        self.assertIn("grid-template-columns:minmax(0,1fr);",
                      d._CSS_PUBLIC)
        self.assertIn("minmax(min(11rem,100%),1fr)", d._CSS_PUBLIC)

    def test_hero_accroche_bornee(self):
        # L'accroche nowrap forçait 344 px de large en 320 px.
        self.assertIn(".hero > * { max-width:100%; min-width:0; }",
                      d._CSS_PUBLIC)

    def test_tableaux_mobiles(self):
        self.assertIn(".tableau-contenu table "
                      "{ min-width:min(520px,100%); }", d._CSS_BASE)
        self.assertIn(".tableau table { font-size:var(--texte-s); }",
                      d._CSS)
        self.assertIn(".tableau td:last-child, "
                      ".tableau th:last-child { text-align:right; }",
                      d._CSS)

    def test_page_erreur(self):
        self.assertIn("overflow-wrap:anywhere;", d._CSS_ERREUR)
        self.assertNotIn("white-space:nowrap", d._CSS_ERREUR)


class TestConfigSansDoublePadding(unittest.TestCase):
    def test_form_config_transparent(self):
        # Les sections portent le padding de carte, le formulaire
        # n'en rajoute pas un second (champs décalés de 32 px).
        self.assertIn("#form-config { display:flex; "
                      "flex-direction:column;\n"
                      "  gap:var(--gap-bloc); padding:0; border:0; "
                      "background:transparent; }", d._CSS)
        self.assertIn(".section-repliable { border:1px solid "
                      "var(--bord);", d._CSS)
        self.assertIn("background:var(--panneau); min-width:0; }",
                      d._CSS)


if __name__ == "__main__":
    unittest.main()
