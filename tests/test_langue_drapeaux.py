"""Drapeaux SVG des sélecteurs de langue (jamais d'emoji drapeau)."""
import re
import unittest

import dashboard


class TestLangueDrapeaux(unittest.TestCase):
    def test_chaque_langue_a_un_drapeau_svg(self):
        for code in dashboard._langues_web():
            drapeau = dashboard._drapeau_langue(code)
            self.assertIn('class="drapeau-langue"', drapeau, code)
            self.assertIn("<svg", drapeau, code)
            self.assertIn('aria-hidden="true"', drapeau, code)
        self.assertIn("<svg", dashboard._drapeau_langue(""))

    def test_aucun_emoji_drapeau(self):
        page = dashboard._page_html("BoukiBot", "")
        # Indicateurs régionaux = emojis drapeaux, cassés sur PC Windows.
        self.assertIsNone(re.search(r"[\U0001F1E6-\U0001F1FF]", page))

    def test_reglage_serveur_et_compte(self):
        page = dashboard._page_html("BoukiBot", "")
        # 13 langues Mon compte + 14 options serveur (auto incluse)
        # + les 2 boutons fermés affichant le choix courant.
        self.assertEqual(page.count('class="drapeau-langue"')
                         + page.count("drapeau-langue-auto"), 29)
        config = page.split('id="cfg-langue-options"', 1)[1]
        config = config.split("</div></div>", 1)[0]
        self.assertEqual(config.count('class="drapeau-langue"')
                         + config.count("drapeau-langue-auto"), 14)
        self.assertIn("Français", config)

    def test_js_clone_le_drapeau_dans_le_bouton(self):
        self.assertIn("cloneNode(true)", dashboard._JS_LANGUE)
        self.assertIn(".drapeau-langue", dashboard._CSS)


if __name__ == "__main__":
    unittest.main()
