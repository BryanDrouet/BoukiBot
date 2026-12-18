"""Configuration : barre de sauvegarde, panneau emojis, scrolls.

Retour de Bryan (captures mobile) : bouton « Enregistrer la
configuration » énorme et coupé sous le bouton info, panneau
emojis coupé en bas avec la barre qui transparaît, scrolls
imbriqués qui piègent le doigt.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestBarreSauvegarde(unittest.TestCase):
    def test_libelles_courts_bouton_une_ligne(self):
        page = d._page_html("BoukiBot", "", "fr", "/")
        self.assertIn(">Non enregistré</span>", page)
        self.assertIn('aria-label="Enregistrer la configuration">'
                      "Enregistrer</button>", page)
        self.assertNotIn(">Enregistrer la configuration</button>", page)

    def test_compacte_sans_superposition_info(self):
        # Place du bouton info réservée, bouton jamais écrasé par
        # le texte, menus (z 45/46) au-dessus de la barre (z 40).
        self.assertIn(".barre-enregistrer { bottom:var(--gouttiere); "
                      "z-index:40;", d._CSS)
        # Pleine largeur utile, place du bouton info réservée.
        self.assertIn("width:calc(100% - var(--cible) - "
                      "var(--espace-3));", d._CSS)
        self.assertIn("justify-content:space-between;", d._CSS)
        self.assertIn("margin-inline-end:calc(var(--cible) + "
                      "var(--espace-3));", d._CSS)
        self.assertIn(".barre-enregistrer .bouton { flex:none; "
                      "width:auto;", d._CSS)
        self.assertIn("white-space:nowrap; }", d._CSS)
        # Contenu dégagé : ancres/focus jamais sous la barre.
        self.assertIn("html { scroll-padding-bottom:calc(var(--cible)",
                      d._CSS)


class TestPanneauEmojis(unittest.TestCase):
    def test_coquille_opaque_contenu_defilant_fondu(self):
        # Le fondu est sur le contenu qui défile, pas sur la
        # coquille : bordure et fond intacts, rien ne transparaît.
        self.assertIn(".panneau-emojis { position:fixed; z-index:49;",
                      d._CSS)
        self.assertIn("overflow:hidden; display:flex; "
                      "flex-direction:column;", d._CSS)
        self.assertIn(".panneau-emojis-contenu { flex:1; min-height:0; "
                      "overflow-y:auto;", d._CSS)
        self.assertIn(".panneau-emojis-contenu, ", d._JS_LANGUE)
        self.assertNotIn(".panneau-emojis, ", d._JS_LANGUE)
        # Recherche fixe hors du scroll, contenu seul rerendu.
        self.assertIn('"panneau-emojis-entete"', d._JS)
        self.assertIn("contenuEmojis.replaceChildren();", d._JS)
        self.assertNotIn("panneauEmojis.replaceChildren();", d._JS)

    def test_position_bornee_au_viewport(self):
        self.assertIn("function positionnerPanneauEmojis(bouton)",
                      d._JS)
        self.assertIn("dispoHaut > dispoBas", d._JS)
        # Tout l'espace possible : pleine largeur (plafond
        # desktop centré), toute la hauteur du côté le plus
        # libre, réserve en bas pour barre de sauvegarde et
        # bouton info, aucun plafond à 288 px / 60 %.
        self.assertIn("width:calc(100vw - 1rem); max-width:72rem;",
                      d._CSS)
        self.assertIn("Math.min(window.innerWidth - 2 * marge, 1152)",
                      d._JS)
        self.assertIn("panneauEmojis.style.height = hauteur", d._JS)
        self.assertIn("reserveBas = 76", d._JS)
        self.assertNotIn("offsetHeight, 288", d._JS)
        # Au-dessus de la barre de sauvegarde et du bouton info.
        self.assertIn("z-index:49;", d._CSS)
        # Détaché de son champ au scroll de page : fermé, sauf
        # scroll interne au panneau.
        self.assertIn("panneauEmojis.contains(e.target)", d._JS)


class TestScrollsEtMenus(unittest.TestCase):
    def test_scrolls_non_piegeants(self):
        self.assertIn("html, #liste-items, #liste-salaires, "
                      ".tableau-conteneur {\n  "
                      "overscroll-behavior:auto; }", d._CSS)
        self.assertIn("overscroll-behavior-x:contain; "
                      "overscroll-behavior-y:auto;", d._CSS)
        # Menus en superposition : contenus, au-dessus de la barre.
        self.assertIn(".selecteur-liste-contenu, .liste-options-contenu {\n  "
                      "overscroll-behavior:contain; }", d._CSS)
        self.assertIn("--menu-z:45;", d._CSS_BASE)

    def test_menus_hauteur_bornee(self):
        # Retournement + hauteur selon la place réelle, des deux
        # côtés (sélecteurs rôles/salons et listes déroulantes).
        self.assertIn("versHautSel", d._JS)
        self.assertIn("sel.liste.style.maxHeight", d._JS)
        self.assertIn("liste.options.style.maxHeight", d._JS_LANGUE)
        self.assertNotIn("< 260 &&", d._JS + d._JS_LANGUE)


if __name__ == "__main__":
    unittest.main()
