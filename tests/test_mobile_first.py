"""Mobile-first : base petit écran, min-width pour élargir, 44px."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestMobileFirst(unittest.TestCase):
    def test_aucun_max_width_media(self):
        for css in (d._CSS, d._CSS_PUBLIC, d._CSS_LEGAL):
            self.assertNotIn("@media (max-width", css)
            self.assertIn("@media (min-width:721px)", css)

    def test_base_une_colonne(self):
        self.assertIn(".bouton-info", d._CSS_BASE)
        self.assertIn("grid-template-columns:1fr; }", d._CSS_BASE)
        self.assertIn(".fonction { display:grid; grid-template-columns:1fr;",
                      d._CSS_PUBLIC)
        self.assertIn(".disposition { display:grid; grid-template-columns:1fr;",
                      d._CSS)
        self.assertIn(".grille-champs", d._CSS)
        self.assertIn("overflow-x:clip", d._CSS_BASE)

    def test_nav_modules_et_rail_mobile(self):
        # Pas de burger ni de tiroir : barre d'onglets modules
        # horizontale défilante, rail horizontal en haut sur mobile,
        # vertical à partir de 861px.
        self.assertNotIn("transform:translateX(-105%)", d._CSS)
        self.assertNotIn("#btn-menu-modules", d._CSS)
        self.assertIn(".onglets { display:flex; flex-direction:row;",
                      d._CSS)
        self.assertIn("overflow-x:auto; overflow-y:hidden;\n"
                      "  scroll-padding-inline:var(--espace-2); }",
                      d._CSS)
        self.assertIn(".coquille { display:grid; "
                      "grid-template-columns:minmax(0,1fr);", d._CSS)
        self.assertIn("flex-direction:row; align-items:center; "
                      "gap:var(--espace-3);\n  padding:var(--espace-2) "
                      "var(--espace-3);", d._CSS)
        self.assertIn("overflow-x:auto; overflow-y:hidden", d._CSS)
        self.assertIn(".rail { top:5.5rem; flex-direction:column;", d._CSS)
        self.assertIn("@media (min-width:861px)", d._CSS)
        self.assertIn("@media (min-width:1021px)", d._CSS)

    def test_cibles_44px(self):
        self.assertIn("--cible:44px", d._CSS_BASE)
        self.assertIn("width:var(--cible); height:var(--cible)", d._CSS)
        self.assertNotIn("min-height:2rem", d._CSS_BASE)
        self.assertNotIn("width:42px; height:42px; min-height:42px", d._CSS)

    def test_panneaux_pleine_largeur_et_cartes_sans_icone(self):
        # Fusionne depuis test_responsive_alignements (doublons CSS).
        self.assertIn(".recherche-commandes { width:100%", d._CSS_PUBLIC)
        self.assertNotIn(".recherche-commandes { max-width:42rem",
                         d._CSS_PUBLIC)
        self.assertIn(".statut-grille", d._CSS_PUBLIC)
        self.assertIn("serveur-initiales", d._CSS)

    def test_viewport_toutes_pages(self):
        pages = [
            d._page_publique_html("BoukiBot", "", "https://x", "https://y"),
            d._page_html("BoukiBot", ""),
            d._page_statut_html("BoukiBot", "", {
                "etat": "en ligne", "serveurs": 1, "shards_connectes": 1,
                "nb_shards": 1, "uptime_secondes": 60, "commit": "",
                "verifie_utc": __import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc),
                "shards": [{"id": 0, "latence_ms": 10,
                            "connecte": True}]}, "https://y"),
        ]
        for page in pages:
            self.assertIn('name="viewport"', page)
            self.assertIn("width=device-width, initial-scale=1", page)


if __name__ == "__main__":
    unittest.main()
