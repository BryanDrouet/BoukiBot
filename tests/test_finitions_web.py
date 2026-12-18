"""Finitions web : aucun contrôle natif, langue admin immédiate, footer
simplifié, boutons empilés mobile / côte à côte PC."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestFinitionsWeb(unittest.TestCase):
    def pages(self):
        return [
            d._page_publique_html("BoukiBot", "", "https://x", "https://y"),
            d._page_html("BoukiBot", ""),
            d._page_legale_html("Titre", "<p>x</p>", "BoukiBot"),
        ]

    def test_aucun_select_natif_ni_bouton_ok(self):
        for page in self.pages():
            self.assertNotIn("<select", page)
            self.assertNotIn(">OK</button>", page)
        # Sélecteur de langue : admin (Mon compte) uniquement, langue
        # automatique côté public/légal.
        public, admin, legal = self.pages()
        self.assertNotIn("selecteur-langue", public)
        self.assertNotIn("selecteur-langue", legal)
        self.assertIn("data-liste-deroulante", admin)
        self.assertIn('id="selecteur-langue"', admin)
        for identifiant in ("cfg-langue", "cfg-mode",
                            "mes-donnees-serveur"):
            self.assertIn(f'id="{identifiant}"', admin)
            self.assertIn(f'id="{identifiant}-bouton"', admin)
            self.assertIn(f'id="{identifiant}-options"', admin)
        self.assertIn('role="listbox"', admin)
        self.assertIn('aria-haspopup="listbox"', admin)

    def test_langue_immediate(self):
        self.assertIn("BoukiListes", d._JS_LANGUE)
        self.assertIn('champ.addEventListener("change"', d._JS_LANGUE)
        self.assertIn("location.assign", d._JS_LANGUE)
        self.assertNotIn(".form.submit()", d._JS_LANGUE)
        for touche in ("ArrowDown", "ArrowUp", "Home", "End", "Escape"):
            self.assertIn(touche, d._JS_LANGUE)

    def test_confirmation_maison(self):
        self.assertNotRegex(d._JS, r"(?<![\w.])confirm\(")
        self.assertNotRegex(d._JS, r"(?<![\w.])alert\(")
        self.assertNotRegex(d._JS, r"(?<![\w.])prompt\(")
        self.assertIn("function confirmer(", d._JS)
        self.assertIn('id="voile-confirmation"', self.pages()[1])
        self.assertIn('aria-modal="true"', self.pages()[1])
        self.assertEqual(d._JS.count("await confirmer("), 3)

    def test_footer_simplifie(self):
        for page in self.pages():
            pied = page[page.index('<details class="bouton-info">'):]
            self.assertNotIn("<h2>", pied)
            self.assertIn("bouton-info-panneau", pied)
            self.assertNotIn("<footer", pied)
            self.assertIn("/confidentialite", pied)
            self.assertIn("/statut", pied)
            # Footer minimal : ni contact, ni hébergement, ni suppléments.
            self.assertNotIn("pied-infos", pied)
            self.assertNotIn("OVHcloud", pied)
            self.assertNotIn("espace_gerants", pied)
        self.assertIn(".bouton-info { position:fixed;", d._CSS_BASE)
        # Panneau info : liste propre, aucun point séparateur.
        self.assertNotIn(" · ", pied)
        self.assertIn(".bouton-info-panneau .liens-legaux span "
                      "{ display:none; }", d._CSS_BASE)

    def test_boutons_empiles_puis_cote_a_cote(self):
        base = d._CSS_BASE
        self.assertIn(".actions, .actions-ligne, .modeles { display:flex; "
                      "flex-direction:column;", base)
        self.assertIn(".actions > *, .actions-ligne > *, "
                      ".modeles > button { width:100%; }", base)
        self.assertIn("form > button, form > .bouton { width:100%; }",
                      base)
        self.assertIn(".actions, .actions-ligne, .modeles { "
                      "flex-direction:row;", base)
        self.assertIn("flex-wrap:wrap; align-items:center; width:auto;",
                      base)

    def test_rail_horizontal_mobile(self):
        self.assertIn("overflow-x:auto; overflow-y:hidden", d._CSS)
        self.assertIn(".rail-liste { display:flex; flex-direction:row;",
                      d._CSS)
        self.assertIn(".rail { top:5.5rem; flex-direction:column;",
                      d._CSS)


if __name__ == "__main__":
    unittest.main()


class TestRecuperationEtResolution(unittest.TestCase):
    def test_retry_503_lectures(self):
        self.assertIn("[502, 503, 504]", d._JS)
        self.assertIn("reconnexion", d._JS)
        self.assertIn("Connexion rétablie", d._JS)
        # Écritures jamais rejouées.
        self.assertIn("if (!lecture || !transitoire", d._JS)

    def test_resolution_ids_retroactive(self):
        guild = type("G", (), {
            "id": 1,
            "get_role": lambda self, i: type(
                "R", (), {"name": "Ping annonces"})(),
            "get_channel_or_thread": lambda self, i: type(
                "C", (), {"name": "annonces"})(),
        })()
        publique = d._config_publique({
            "role_ping_annonces": "<@&300000000000000001>",
            "salon_annonces": 200000000000000002,
            "salon_logs": "<#200000000000000003>",
        }, guild)
        self.assertEqual(publique["role_ping_annonces"],
                         "300000000000000001")
        self.assertEqual(publique["role_ping_annonces_nom"],
                         "Ping annonces")
        self.assertEqual(publique["salon_annonces_nom"], "annonces")
        self.assertEqual(publique["salon_logs"], "200000000000000003")
        self.assertIn("normaliserValeurId", d._JS)
        self.assertIn("nomsResolus", d._JS)

    def test_selecteur_emojis(self):
        admin = d._page_html("BoukiBot", "")
        self.assertEqual(admin.count("data-emoji-cible"), 3)
        self.assertIn("EMOJIS_NATIFS", d._JS)
        self.assertIn("cdn.discordapp.com/emojis/", d._JS)
        guild = type("G", (), {"id": 1, "roles": [], "channels": [],
                               "emojis": [type("E", (), {
                                   "id": 400000000000000001,
                                   "name": "Bouken", "animated": False})()]})()
        structure = d.structure_serveur(None, guild)
        self.assertEqual(structure["emojis"][0]["name"], "Bouken")
        self.assertIn("400000000000000001.png", structure["emojis"][0]["url"])
