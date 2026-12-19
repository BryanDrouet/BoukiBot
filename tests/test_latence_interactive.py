"""Graphique latence : pleine largeur, relevé au doigt/souris/clavier."""
import time
import unittest

import dashboard


class TestLatenceInteractive(unittest.TestCase):
    def _points(self):
        maintenant = time.time()
        return [{"t": maintenant - 3600 + i * 300, "ms": 80 + i}
                for i in range(13)]

    def test_pleine_largeur_et_donnees(self):
        html = dashboard._graphique_latence_html(self._points(), "fr")
        self.assertIn("statut-carte-graphique", html)
        self.assertIn('preserveAspectRatio="none"', html)
        self.assertIn('data-points="[[', html)
        # Premier point quasi au bord gauche, dernier quasi au bord droit.
        self.assertIn('points="3.0,', html)
        self.assertIn("717.0,", html)

    def test_interaction_et_accessibilite(self):
        html = dashboard._graphique_latence_html(self._points(), "fr")
        self.assertIn('tabindex="0"', html)
        self.assertIn("graphique-infobulle", html)
        self.assertIn('aria-live="polite"', html)
        self.assertIn("Maintiens pour voir le relevé.", html)
        self.assertIn("Min 80", html)
        js = dashboard._JS_PUBLIC
        for attendu in ("pointerdown", "pointermove", "setPointerCapture",
                        "ArrowRight", "ArrowLeft", "Home", "End",
                        "Intl.DateTimeFormat"):
            self.assertIn(attendu, js)
        css = dashboard._CSS_PUBLIC
        self.assertIn(".graphique-latence", css)
        self.assertIn("touch-action:none", css)
        self.assertIn(".graphique-infobulle", css)
        # Fondu + déplacement fluide, pas d'apparition d'un coup.
        self.assertIn("transition:opacity 180ms ease,left 120ms", css)
        self.assertIn(".graphique-infobulle.visible", css)
        self.assertIn('classList.add("visible")', js)
        self.assertIn("requestAnimationFrame", js)
        # Scroll fluide uniformisé, coupé en reduced-motion.
        self.assertIn("scroll-behavior:smooth", css)
        self.assertIn(".tableau-contenu, .modale-contenu, .selecteur-liste-contenu,",
                      dashboard._CSS_BASE)

    def test_page_statut_charge_le_js(self):
        etat = {"etat": "en ligne", "serveurs": 2, "shards_connectes": 1,
                "nb_shards": 1, "uptime_secondes": 600, "commit": "abc",
                "shards": [{"id": 0, "latence_ms": 90, "connecte": True}],
                "historique_latence": self._points(),
                "verifie_utc": __import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc)}
        page = dashboard._page_statut_html("BoukiBot", "", etat,
                                           "https://admin.example.com",
                                           "fr")
        self.assertIn("/static/public.js", page)
        self.assertIn("graphique-latence", page)


if __name__ == "__main__":
    unittest.main()
