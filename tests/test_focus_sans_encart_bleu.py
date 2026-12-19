"""Pas d'encart bleu navigateur au clic/tap ; focus clavier vert en
fondu fluide, qui suit l'arrondi de chaque élément."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestFocusSansEncartBleu(unittest.TestCase):
    def test_tap_highlight_supprime_partout(self):
        for css in (d._CSS, d._CSS_PUBLIC, d._CSS_LEGAL, d._CSS_ERREUR):
            self.assertIn("-webkit-tap-highlight-color:transparent", css)
        for chemin in ("erreurs/coolify-503.html",
                       "erreurs/cloudflare-worker.js"):
            with open(os.path.join(RACINE, chemin),
                      encoding="utf-8") as f:
                self.assertIn("-webkit-tap-highlight-color:transparent",
                              f.read())

    def test_focus_vert_en_fondu_sans_rayon_impose(self):
        css = d._CSS_BASE
        self.assertIn("outline:3px solid transparent", css)
        self.assertIn("transition:outline-color var(--transition)", css)
        self.assertIn(":focus-visible { outline-color:var(--vert); }", css)
        self.assertIn(":focus:not(:focus-visible) "
                      "{ outline-color:transparent; }", css)
        # L'ancien rayon imposé cassait les arrondis pilule/rond.
        self.assertNotIn(":focus-visible { outline:3px solid var(--vert);"
                         " outline-offset:2px;\n"
                         "  border-radius:var(--rayon-xs); }", css)

    def test_reduced_motion_coupe_le_fondu(self):
        self.assertIn("prefers-reduced-motion: reduce", d._CSS_BASE)
        self.assertIn("transition:none !important", d._CSS_BASE)
        self.assertIn("prefers-reduced-motion: reduce", d._CSS_ERREUR)


if __name__ == "__main__":
    unittest.main()
