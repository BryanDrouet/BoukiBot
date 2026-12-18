"""Sélection de serveur épurée : cartes icône + nom, pas de rail."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestSelectionEpuree(unittest.TestCase):
    def test_cartes_sans_description(self):
        js = d._JS
        # Plus de description secondaire sous le nom du serveur.
        self.assertNotIn('T("Gérer ce serveur"', js)
        self.assertNotIn('T("Ajouter BoukiBot +"', js)
        # L'action reste annoncée aux lecteurs d'écran.
        self.assertIn('T("Gérer ", "Manage ") + nom', js)
        self.assertIn('T("Ajouter BoukiBot à ", "Add BoukiBot to ")', js)
        # Nom seul, tronqué proprement, centré avec l'icône.
        css = d._CSS_SPECIFIQUE
        self.assertIn(".serveur { align-items:center; }", css)
        self.assertIn(".serveur .texte-principal { min-width:0; flex:1; }",
                      css)

    def test_rail_masque_en_selection(self):
        js = d._JS
        self.assertIn('const enSelection = vue === "vue-serveurs";', js)
        self.assertIn('$("rail-serveurs").hidden = enSelection;', js)
        self.assertIn('$("coquille").classList.toggle("sans-rail", '
                      'enSelection);', js)
        css = d._CSS_SPECIFIQUE
        # Le display:flex du rail ne doit pas annuler hidden,
        # et la liste prend toute la largeur sans le rail.
        self.assertIn(".rail[hidden] { display:none; }", css)
        self.assertIn(".coquille.sans-rail "
                      "{ grid-template-columns:minmax(0,1fr); }", css)


if __name__ == "__main__":
    unittest.main()
