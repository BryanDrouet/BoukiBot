"""Chips rôles/salons contenues : mère opaque, fils défilant."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestChipsContenues(unittest.TestCase):
    def test_mere_opaque_bordure_intacte(self):
        # La mère porte fond et bordure, coupe tout dépassement,
        # et ne défile pas elle-même.
        self.assertIn(".selecteur-boite { display:flex; min-width:0;",
                      d._CSS)
        mere = d._CSS.split(".selecteur-boite {", 1)[1].split("}", 1)[0]
        self.assertIn("overflow:hidden", mere)
        self.assertIn("background:var(--fond)", mere)
        self.assertIn("border:1px solid var(--bord-fort)", mere)
        self.assertNotIn("overflow-x:auto", mere)

    def test_contenu_fils_defile_et_porte_le_fondu(self):
        contenu = d._CSS.split(".selecteur-contenu { display:flex;", 1)[1] \
            .split("}", 1)[0]
        self.assertIn("overflow-x:auto", contenu)
        self.assertIn("flex:1", contenu)
        self.assertIn("min-width:0", contenu)
        self.assertIn("gap:var(--espace-2)", contenu)
        # Fondu sur le fils uniquement, jamais sur la mère.
        self.assertIn('".selecteur-contenu, .tableau-contenu, .modale-contenu";',
                      d._JS_LANGUE)
        self.assertNotIn('".selecteur-boite,', d._JS_LANGUE)

    def test_chips_dans_le_contenu(self):
        # Tous les sélecteurs (rôles, salons, items, salaires)
        # partagent le même composant mère + contenu.
        self.assertIn('sel.contenu = el("div", null, '
                      '"selecteur-contenu");', d._JS)
        self.assertIn("sel.boite.appendChild(sel.contenu);", d._JS)
        self.assertIn("sel.contenu.appendChild(sel.recherche);",
                      d._JS)
        self.assertIn("sel.contenu.insertBefore(chip, "
                      "sel.recherche);", d._JS)
        self.assertNotIn("sel.boite.appendChild(sel.recherche);",
                         d._JS)
        self.assertNotIn("sel.boite.insertBefore(chip", d._JS)

    def test_chip_contenue_par_la_mere(self):
        # Nom complet conservé : le scroll interne le révèle,
        # la mère coupe tout ce qui dépasserait.
        chip = d._CSS.split(".chip {", 1)[1].split("}", 1)[0]
        self.assertIn("flex:none", chip)
        self.assertIn("white-space:nowrap", chip)


if __name__ == "__main__":
    unittest.main()
