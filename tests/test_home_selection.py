"""Home du rail et logo : retour sélection, badge retiré."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestHomeSelection(unittest.TestCase):
    def test_home_retour_selection_depuis_toute_vue(self):
        js = d._JS
        # Affichage immédiat de la sélection, pas seulement un
        # rechargement de liste (bug : depuis un serveur, la vue
        # dashboard restait affichée).
        self.assertIn("function ouvrirSelection(pousser) {", js)
        self.assertIn('montrer("vue-serveurs");', js)
        self.assertIn('$("rail-accueil").addEventListener("click", '
                      '() => ouvrirSelection());', js)
        self.assertIn('$("marque-accueil").addEventListener("click"',
                      js)
        self.assertIn("ouvrirSelection(false);", js)

    def test_badge_non_desactivable_retire(self):
        page = d._page_html("BoukiBot", None, "fr")
        self.assertNotIn("Non désactivable", page)
        self.assertNotIn("badge-actif", page)
        self.assertNotIn("web.admin.toujours_actif", d._TEXTES_WEB)


if __name__ == "__main__":
    unittest.main()
