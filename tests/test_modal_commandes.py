"""Site public : accueil simplifié, modal de description des commandes."""
import glob
import json
import os
import unittest

import dashboard

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def page(langue="fr"):
    return dashboard._page_publique_html(
        "BoukiBot", "", "https://example.com/invite",
        "https://example.com/admin", langue)


class TestAccueilSimplifie(unittest.TestCase):
    def test_sections_retirees(self):
        texte = page()
        self.assertNotIn("apercu-placeholder", texte)
        self.assertNotIn("Aperçu à venir", texte)
        # Ni cartes fonctionnalités, ni section panel en doublon.
        self.assertNotIn('class="fonction', texte)
        self.assertNotIn('id="fonctionnalites"', texte)
        self.assertNotIn('id="panel"', texte)
        for titre in ("Banque et salaires", "Boutique du serveur",
                      "Jeux et crime", "À ta façon",
                      "Tout se règle depuis le panel"):
            self.assertNotIn(titre, texte)
        # Héros, open source et commandes restent.
        self.assertIn('class="hero"', texte)
        self.assertIn('id="open-source"', texte)
        self.assertIn('id="commandes"', texte)
        # CSS mort retiré aussi.
        for mort in ("#fonctionnalites", ".fonction {", ".apercu {",
                     ".chips-commandes", ".section.panel"):
            self.assertNotIn(mort, dashboard._CSS_PUBLIC)


class TestModalCommandes(unittest.TestCase):
    def test_liste_cliquable(self):
        texte = page()
        # Une ligne-bouton par commande, plus de chips de sections.
        self.assertNotIn('class="chip"', texte)
        self.assertEqual(
            texte.count('<li><button type="button"><code>'),
            len(dashboard._COMMANDES_PUBLIQUES))
        # Modal accessible, fermée au départ.
        self.assertIn('id="mc" class="voile-c" hidden', texte)
        self.assertIn('role="dialog" aria-modal="true"', texte)
        self.assertIn('id="mc-nom"', texte)
        self.assertIn('id="mc-desc"', texte)
        self.assertIn('id="mc-detail"', texte)
        self.assertIn('id="mc-ex"', texte)
        self.assertIn('id="mc-copier" data-copier=""', texte)
        self.assertIn("Copier la commande", texte)
        self.assertIn('aria-label="Fermer"', texte)
        # Page toujours sous le budget de poids.
        self.assertLess(len(texte.encode()), 14000)

    def test_js_modal(self):
        js = dashboard._JS_PUBLIC
        self.assertIn('getElementById("mc")', js)
        self.assertIn("/commandes.json?lang=", js)
        self.assertIn('e.key === "Escape"', js)
        self.assertIn("e.target === voile", js)
        self.assertIn('classList.add("visible")', js)
        self.assertIn('"/roulette montant:50 case:rouge"', js)
        self.assertNotRegex(js, r"\.innerHTML\s*=")
        css = dashboard._CSS_PUBLIC
        self.assertIn(".voile-c.visible { opacity:1; }", css)
        self.assertIn("transition:opacity 200ms ease", css)

    def test_details_json_toutes_langues(self):
        # Le handler sert un détail par commande, dans la langue.
        import asyncio

        class FausseRequete:
            query = {"lang": "es"}
            headers = {}
            cookies = {}
            app = {"env": {}}

        reponse = asyncio.run(
            dashboard.commandes_details(FausseRequete()))
        details = json.loads(reponse.text)
        self.assertEqual(len(details),
                         len(dashboard._COMMANDES_PUBLIQUES))
        self.assertEqual(details["/banque solde"],
                         "Efectivo, banco y total de un vistazo.")
        self.assertEqual(reponse.headers["Cache-Control"],
                         "public, max-age=3600")

    def test_i18n_descriptions_13_locales(self):
        catalogues = {}
        for chemin in sorted(glob.glob(
                os.path.join(RACINE, "locales", "*.json"))):
            with open(chemin, encoding="utf-8") as fichier:
                catalogues[os.path.basename(chemin)] = json.load(fichier)
        self.assertEqual(len(catalogues), 13)
        reference = set(next(iter(catalogues.values())))
        for nom, catalogue in catalogues.items():
            self.assertEqual(set(catalogue), reference, nom)
            self.assertNotIn("web.public.apercu_a_venir", catalogue)
            for retiree in ("web.public.economie_titre",
                            "web.public.boutique_titre",
                            "web.public.jeux_titre",
                            "web.public.perso_titre",
                            "web.public.panel_titre",
                            "web.public.panel_texte",
                            "web.public.ouvrir_gerants",
                            "web.public.ajouter_nom"):
                self.assertNotIn(retiree, catalogue)
            for _commande, slug, *_reste in \
                    dashboard._COMMANDES_PUBLIQUES:
                for prefixe in ("web.public.commande.",
                                "web.public.commande_detail."):
                    texte = catalogue[prefixe + slug]
                    self.assertTrue(texte.strip(), (nom, prefixe, slug))
                    # Détail secondaire : une ligne courte.
                    if "detail" in prefixe:
                        self.assertLessEqual(len(texte), 60,
                                             (nom, slug, texte))
            self.assertTrue(catalogue["web.public.fermer"])
            self.assertTrue(catalogue["web.public.exemple"])


if __name__ == "__main__":
    unittest.main()
