"""Fondu définitif : jamais de masque sur une mère à bordure/fond.

Règle unique pour tous les menus/panneaux (langue, mode, rôles,
salons, emojis, listes maison, modal commandes, panneau info) :
mère opaque, bordure intacte, overflow hidden ; seul le contenu
fils défile et porte le fondu. Sinon le masque rend le panneau
transparent et le texte derrière transparaît (capture Bryan,
menu langue ouvert vers le haut, 18 décembre 2026).
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

MERES = (".liste-options", ".selecteur-liste", ".panneau-emojis",
         ".rail", ".onglets", ".selecteur-boite",
         ".bouton-info-panneau", ".modale-c", ".modale-confirmation")
CONTENUS = (".liste-options-contenu", ".selecteur-liste-contenu",
            ".panneau-emojis-contenu", ".rail-contenu",
            ".onglets-contenu", ".selecteur-contenu")


def regles(css):
    """(sélecteurs, corps) pour chaque règle CSS simple."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for selecteurs, corps in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        yield [s.strip() for s in selecteurs.split(",")], corps


class TestMenusFonduDefinitif(unittest.TestCase):
    def test_masque_jamais_sur_mere(self):
        # Le JS du fondu ne branche que des contenus fils.
        selecteur_js = re.search(
            r'const SELECTEUR = (.*?);', d._JS_LANGUE, flags=re.S).group(1)
        for mere in MERES:
            self.assertNotIn(f'"{mere},', selecteur_js)
            self.assertNotIn(f'"{mere}"', selecteur_js)
        for contenu in CONTENUS:
            self.assertIn(contenu, selecteur_js)

    def test_aucun_scroller_avec_bordure_ou_fond(self):
        # Toute zone branchée au fondu : sa règle propre ne doit
        # porter ni bordure, ni fond, ni ombre (sinon le masque
        # les rend transparents). Les listes en flux (commandes,
        # items, salaires, tableau) n'en ont pas : le fondu révèle
        # le fond opaque du parent, jamais le texte d'une autre
        # couche en superposition.
        zones = CONTENUS + (".liste-repli", ".tableau-conteneur",
                            "#liste-items", "#liste-salaires")
        for selecteurs, corps in regles(d._CSS):
            for zone in zones:
                if zone in selecteurs and "overflow" in corps:
                    for interdit in ("border:", "background:",
                                     "box-shadow:"):
                        self.assertNotIn(
                            interdit, corps,
                            f"{zone} porte {interdit} : fondu sur "
                            "la mauvaise div")

    def test_meres_opaques_bordure_intacte(self):
        for mere in (".liste-options", ".selecteur-liste",
                     ".panneau-emojis"):
            corps = next(c for s, c in regles(d._CSS_BASE)
                         if mere in s and "position:" in c)
            self.assertIn("overflow:hidden", corps, mere)
            self.assertIn("background:var(--panneau)", corps, mere)
            self.assertIn("border:1px solid", corps, mere)
            self.assertNotIn("overflow-y:auto", corps, mere)
        for contenu in (".liste-options-contenu",
                        ".selecteur-liste-contenu",
                        ".panneau-emojis-contenu"):
            corps = next(c for s, c in regles(d._CSS_BASE)
                         if contenu in s and "overflow-y:auto" in c)
            self.assertIn("min-height:0", corps, contenu)

    def test_structure_mere_fils(self):
        html = d._liste_deroulante(
            "cfg-langue", [("fr", "Français"), ("en", "English")], "fr")
        self.assertIn('<div class="liste-options" '
                      'id="cfg-langue-options" hidden>'
                      '<div class="liste-options-contenu" '
                      'role="listbox">', html)
        # Rôles/salons : mère div + ul contenu, options dans le fils.
        self.assertIn('sel.liste = el("div", null, "selecteur-liste")',
                      d._JS)
        self.assertIn('el("ul", null, "selecteur-liste-contenu")',
                      d._JS)
        self.assertIn("sel.listeContenu.appendChild(li)", d._JS)
        self.assertIn("liste.contenu.replaceChildren()", d._JS_LANGUE)
        self.assertIn("liste.contenu.appendChild(bouton)",
                      d._JS_LANGUE)

    def test_superpositions_bornees(self):
        # Menus au-dessus du contenu et de la barre de sauvegarde
        # (z 40), sous les notifications (z 60) ; emojis au-dessus
        # du bouton info (z 48) ; modal/info bornés au viewport.
        self.assertIn("--menu-z:45;", d._CSS_BASE)
        self.assertIn(".panneau-emojis { position:fixed; z-index:49;",
                      d._CSS_BASE)
        self.assertIn(".toast-conteneur { position:fixed;", d._CSS_BASE)
        self.assertIn("z-index:60;", d._CSS_BASE)
        for panneau in (".bouton-info-panneau", ".modale-c",
                        ".modale-confirmation"):
            corps = next(c for s, c in regles(
                d._CSS + d._CSS_PUBLIC)
                         if panneau in s and "max-height" in c)
            self.assertIn("100dvh", corps, panneau)
            self.assertIn("background:var(--panneau)", corps, panneau)

    def test_menu_au_dessus_des_deux_barres(self):
        # Rail z 9, onglets z 8 : panneau relevé à 47 quand un
        # menu est ouvert, sinon l'animation piège le menu dessous.
        self.assertIn(".rail { position:sticky; top:3.3125rem; "
                      "z-index:9;", d._CSS)
        self.assertIn("z-index:8;", d._CSS)
        self.assertIn(".panneau:has(.liste-options:not([hidden]),",
                      d._CSS)
        self.assertIn(".selecteur-liste:not([hidden])) {",
                      d._CSS)
        self.assertIn("position:relative; z-index:47; }", d._CSS)

    def test_globe_automatique_retreci_avec_marge(self):
        self.assertIn('class="drapeau-langue drapeau-langue-auto"',
                      d._drapeau_langue(""))
        self.assertNotIn("drapeau-langue-auto", d._drapeau_langue("fr"))
        corps = next(c for s_, c in regles(d._CSS_BASE)
                     if ".drapeau-langue-auto" in s_)
        self.assertIn("padding:2.5px 5px", corps)


if __name__ == "__main__":
    unittest.main()
