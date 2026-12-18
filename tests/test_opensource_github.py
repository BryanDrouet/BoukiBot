"""Widget open source / GitHub de la vitrine publique.

Couvre : section « Open source » (licence PolyForm Noncommercial,
modification libre, vente interdite) avec bouton Star et compteur
stars/forks du dépôt public BryanDrouet/BoukiBot, cache serveur
d'une heure rafraîchi en arrière-plan (la page n'attend jamais
GitHub), repli propre sans compteur si l'API est injoignable ou
rate-limitée, opt-out BOUKIBOT_GITHUB_STATS=0, i18n 13 locales
(secondaire d'une ligne), poids de page publique < 14 Ko compteur
compris, et promotion du site dans le README (bloc à conserver côté
dépôt public lors des synchronisations neutralisées).
"""
import asyncio
import glob
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INVITATION = d.lien_invitation({})
ADMIN = "https://admin-boukibot.example.com/"
CLES = ("web.public.opensource_titre", "web.public.opensource_texte",
        "web.public.opensource_star", "web.public.opensource_compteur")


def _page(langue="fr", stats=None):
    return d._page_publique_html("BoukiBot", "", INVITATION, ADMIN,
                                 langue=langue, stats_github=stats)


def _app_cache(stars=None, forks=None, expire=0.0, actif=False):
    return {"github_stats": {"stars": stars, "forks": forks,
                             "expire": expire, "en_cours": False},
            "github_stats_actif": actif}


class _FausseReponse:
    def __init__(self, status=200, donnees=None, headers=None):
        self.status = status
        self._donnees = donnees
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return self._donnees


class _FausseSession:
    """Remplace aiohttp.ClientSession : aucune sortie réseau."""

    reponse = None
    erreur = None
    urls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url):
        type(self).urls.append(url)
        if type(self).erreur is not None:
            raise type(self).erreur
        return type(self).reponse


class TestWidgetHtml(unittest.TestCase):
    def test_section_avec_compteur(self):
        page = _page(stats=(12, 3))
        self.assertIn('id="open-source"', page)
        self.assertIn("Open source, modifiable librement", page)
        self.assertIn("PolyForm Noncommercial : vente interdite.", page)
        self.assertIn('href="https://github.com/BryanDrouet/BoukiBot"',
                      page)
        self.assertIn("★ Star sur GitHub", page)
        self.assertIn("BryanDrouet/BoukiBot", page)
        self.assertIn("★</span> 12 · ⑂ 3", page)
        self.assertIn('aria-label="12 stars et 3 forks sur GitHub"', page)
        # Principal clair, secondaire une ligne, aucun JS externe.
        self.assertIn('class="texte-principal" id="titre-open-source"',
                      page)
        self.assertIn('class="texte-secondaire">PolyForm', page)
        self.assertNotIn("github.io", page)
        self.assertNotIn("shields", page)

    def test_repli_sans_compteur(self):
        page = _page(stats=None)
        self.assertIn('href="https://github.com/BryanDrouet/BoukiBot"',
                      page)
        self.assertIn("★ Star sur GitHub", page)
        self.assertIn("BryanDrouet/BoukiBot</span>", page)
        self.assertNotIn("⑂", page)
        self.assertNotIn("stars et", page)

    def test_grands_nombres_groupes(self):
        page = _page(stats=(12345, 678))
        self.assertIn("★</span> 12 345 · ⑂ 678", page)

    def test_poids_page_avec_compteur(self):
        self.assertLess(len(_page(stats=(12, 3)).encode()), 14000)
        self.assertLess(len(_page().encode()), 14000)

    def test_css_vert_rouge_mobile(self):
        css = d._CSS_PUBLIC
        self.assertIn(".section.github", css)
        self.assertIn("border-color:var(--bord-vert)", css)
        self.assertIn(".github-compteur .etoile { color:var(--rouge); }",
                      css)
        self.assertIn(".github-compteur", css)
        # Descriptions de commandes : secondaire une ligne via le
        # sélecteur parent (pas de classe répétée 32 fois).
        self.assertIn(".liste-repli span", css)
        bloc = css.split(".liste-repli span", 1)[1].split("}", 1)[0]
        self.assertIn("white-space:nowrap", bloc)
        self.assertIn("text-overflow:ellipsis", bloc)


class TestI18n(unittest.TestCase):
    def test_13_locales_parite_et_secondaire_court(self):
        catalogues = {}
        for chemin in sorted(glob.glob(os.path.join(
                RACINE, "locales", "*.json"))):
            with open(chemin, encoding="utf-8") as fichier:
                catalogues[os.path.basename(chemin)] = json.load(fichier)
        self.assertEqual(len(catalogues), 13)
        reference = set(next(iter(catalogues.values())))
        for nom, catalogue in catalogues.items():
            self.assertEqual(set(catalogue), reference, nom)
            for cle in CLES:
                self.assertTrue(catalogue[cle].strip(), (nom, cle))
                self.assertNotIn("web.public", catalogue[cle])
            # Secondaire d'une ligne maximum en 390 px.
            self.assertLessEqual(
                len(catalogue["web.public.opensource_texte"]), 46, nom)
            self.assertIn(
                "PolyForm Noncommercial",
                catalogue["web.public.opensource_texte"], nom)

    def test_rendu_toutes_langues(self):
        for langue in ("fr", "en", "de", "es", "it", "nl", "pl", "pt",
                       "ru", "ar", "ja", "ko", "zh"):
            page = _page(langue=langue, stats=(1, 0))
            self.assertIn('id="open-source"', page, langue)
            self.assertNotIn("web.public.opensource", page, langue)
            self.assertIn("PolyForm Noncommercial", page, langue)


class TestCacheGithub(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._vraie_session = d.ClientSession
        d.ClientSession = _FausseSession
        _FausseSession.reponse = None
        _FausseSession.erreur = None
        _FausseSession.urls = []

    def tearDown(self):
        d.ClientSession = self._vraie_session

    def test_validation_reponse(self):
        self.assertEqual(d._stats_github_valides(
            {"stargazers_count": 12, "forks_count": 3}), (12, 3))
        for donnees in (None, [], {}, {"stargazers_count": -1,
                                       "forks_count": 0},
                        {"stargazers_count": True, "forks_count": 0},
                        {"stargazers_count": "12", "forks_count": 0},
                        {"message": "API rate limit exceeded"}):
            self.assertIsNone(d._stats_github_valides(donnees), donnees)

    async def test_rafraichissement_succes_cache_1h(self):
        _FausseSession.reponse = _FausseReponse(
            200, {"stargazers_count": 12, "forks_count": 3})
        app = _app_cache()
        avant = time.time()
        await d._rafraichir_stats_github(app)
        self.assertEqual(_FausseSession.urls, [d._API_GITHUB_DEPOT])
        self.assertEqual(d._stats_github(app), (12, 3))
        self.assertGreaterEqual(app["github_stats"]["expire"],
                                avant + 3500)
        self.assertFalse(app["github_stats"]["en_cours"])

    async def test_echec_garde_anciennes_valeurs(self):
        _FausseSession.erreur = OSError("GitHub injoignable")
        app = _app_cache(stars=12, forks=3, expire=0.0)
        avant = time.time()
        await d._rafraichir_stats_github(app)
        self.assertEqual(d._stats_github(app), (12, 3))
        # Réessai différé (15 min), pas à chaque visite.
        self.assertGreaterEqual(app["github_stats"]["expire"],
                                avant + 800)
        self.assertLess(app["github_stats"]["expire"], avant + 1000)

    async def test_rate_limit_attend_reset(self):
        reset = int(time.time()) + 1800
        _FausseSession.reponse = _FausseReponse(
            403, {"message": "API rate limit exceeded"},
            {"X-RateLimit-Reset": str(reset)})
        app = _app_cache()
        await d._rafraichir_stats_github(app)
        self.assertIsNone(d._stats_github(app))
        self.assertGreaterEqual(app["github_stats"]["expire"], reset - 5)

    async def test_page_nattend_jamais_le_reseau(self):
        _FausseSession.reponse = _FausseReponse(
            200, {"stargazers_count": 7, "forks_count": 1})
        app = _app_cache(actif=True)
        # Cache vide et expiré : retour immédiat sans compteur, le
        # rafraîchissement part en arrière-plan.
        self.assertIsNone(d._stats_github(app))
        for _ in range(50):
            if d._stats_github(app) == (7, 1):
                break
            await asyncio.sleep(0.01)
        self.assertEqual(d._stats_github(app), (7, 1))

    def test_inactif_sans_demarrage_reel(self):
        app = d.creer_app(None, None, env={})
        self.assertFalse(app["github_stats_actif"])
        self.assertIsNone(d._stats_github(app))

    def test_opt_out_env(self):
        for valeur in ("0", "false", "non", "off"):
            self.assertFalse(d._github_stats_active(
                {"BOUKIBOT_GITHUB_STATS": valeur}), valeur)
        for valeur in ("", "1", "oui"):
            self.assertTrue(d._github_stats_active(
                {"BOUKIBOT_GITHUB_STATS": valeur}), valeur)
        app = d.creer_app(None, None,
                          env={"BOUKIBOT_GITHUB_STATS": "0"},
                          github_stats=True)
        self.assertFalse(app["github_stats_actif"])


class TestReadme(unittest.TestCase):
    def test_site_promu_et_bloc_public_documente(self):
        with open(os.path.join(RACINE, "README.md"),
                  encoding="utf-8") as fichier:
            readme = fichier.read()
        tete = readme[:3000]
        self.assertIn("https://boukibot.bryan.ovh", tete)
        self.assertIn("Site officiel", tete)
        self.assertIn("img.shields.io/github/stars/BryanDrouet/BoukiBot",
                      tete)
        # Bloc site officiel conservé tel quel côté public.
        self.assertIn("github.com/BryanDrouet/BoukiBot", tete)
        # Licence alignée sur le choix de Bryan, plus de CC BY.
        self.assertIn("PolyForm Noncommercial", readme)
        self.assertNotIn("CC BY", readme)
        self.assertNotIn("Creative Commons", readme)


if __name__ == "__main__":
    unittest.main()
