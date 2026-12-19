"""Fondu de débordement : bord transparent quand ça dépasse."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

ZONES = (".liste-repli", ".rail-contenu", ".onglets-contenu",
         ".selecteur-liste-contenu",
         ".liste-options-contenu", ".panneau-emojis-contenu",
         ".selecteur-contenu",
         ".tableau-contenu", ".modale-contenu")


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
        # Fondu seulement s'il reste du contenu de ce côté,
        # proportionnel : jamais d'apparition d'un coup.
        self.assertIn("Math.min(FONDU_MAX, distance)", d._JS_LANGUE)
        self.assertIn('setProperty("--f-" + bord', d._JS_LANGUE)
        self.assertIn("@property --f-haut", d._CSS_BASE)
        self.assertIn("transition:--f-haut 240ms ease", d._CSS_BASE)
        # Le masque est sur le contenu qui défile, pas sur les
        # mères collantes rail/onglets (fond opaque conservé).
        self.assertNotIn('".rail,', d._JS_LANGUE)
        self.assertNotIn('".onglets,', d._JS_LANGUE)
        self.assertNotIn('".selecteur-boite,', d._JS_LANGUE)
        self.assertIn('addEventListener("scroll"', d._JS_LANGUE)
        self.assertIn("MutationObserver", d._JS_LANGUE)
        self.assertIn("ResizeObserver", d._JS_LANGUE)

    def test_listes_boutique_salaires_plafonnees(self):
        # Tableaux uniformes plafonnés, mère opaque, fils défilant.
        self.assertIn(".tableau-contenu { max-height:22rem;", d._CSS)
        self.assertIn(".tableau { background:var(--panneau);", d._CSS)
        self.assertNotIn('".tableau,', d._JS_LANGUE)


if __name__ == "__main__":
    unittest.main()


class TestOngletsSansServeur(unittest.TestCase):
    def test_categories_masquees_sans_serveur(self):
        page = d._page_html("BoukiBot", "", "fr", "/")
        self.assertIn('id="barre-modules" class="onglets" '
                      'role="tablist" hidden', page)
        self.assertIn('<div class="rail-contenu">', page)
        self.assertIn('<div class="onglets-contenu">', page)
        self.assertIn('class="zone-panel sans-onglets"', page)
        # Affichées seulement vue dashboard avec serveur choisi.
        self.assertIn('vue === "vue-dashboard" && '
                      'Boolean(etat.serveurId)', d._JS)
        self.assertIn('$("barre-modules").hidden = !avecServeur;',
                      d._JS)
        self.assertIn(".zone-panel.sans-onglets", d._CSS)
        # Mères opaques, défilement sur le contenu interne.
        self.assertIn(".rail { position:sticky;", d._CSS)
        self.assertIn(".rail-contenu { display:flex;", d._CSS)
        self.assertIn(".onglets-contenu { display:flex;", d._CSS)
