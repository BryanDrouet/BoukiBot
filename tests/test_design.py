"""Design BoukiBot : système partagé public/admin/légal, accessibilité,
motion et mentions légales à jour.

Pages servies via aiohttp TestClient (aucun réseau, aucun secret),
dans le style de tests/test_dashboard.py.

"""
import glob
import json
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


def _luminance(hexa):
    canaux = [int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    canaux = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
              for c in canaux]
    return 0.2126 * canaux[0] + 0.7152 * canaux[1] + 0.0722 * canaux[2]


def _contraste(a, b):
    la, lb = _luminance(a), _luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


class TestContrastes(unittest.TestCase):
    """WCAG 2.2 AA : texte ≥ 4,5:1, limites de composants ≥ 3:1."""

    def test_texte(self):
        paires = [
            ("#f0f4ee", "#0a100b"),   # texte / fond
            ("#f0f4ee", "#111a12"),   # texte / panneau
            ("#aebfae", "#111a12"),   # muet / panneau
            ("#aebfae", "#1a281c"),   # muet / panneau2
            ("#35c759", "#111a12"),   # vert / panneau
            ("#6fe08a", "#111a12"),   # vert clair / panneau
            ("#071008", "#35c759"),   # sombre / bouton vert
            ("#071008", "#6fe08a"),   # sombre / vert survol
            ("#ff8a7a", "#111a12"),   # erreur / panneau
            ("#ff8a7a", "#331512"),   # erreur / fond erreur
            ("#5ee08a", "#111a12"),   # succès / panneau
            ("#5ee08a", "#12351c"),   # succès / fond succès
            ("#ff6b5e", "#111a12"),   # rouge / panneau
            ("#ff6b5e", "#0a100b"),   # rouge / fond
        ]
        for avant, arriere in paires:
            self.assertGreaterEqual(_contraste(avant, arriere), 4.5,
                                    (avant, arriere))

    def test_limites_composants(self):
        for fond in ("#0a100b", "#111a12", "#1a281c"):
            self.assertGreaterEqual(_contraste("#6f9a72", fond), 3.0, fond)
        # Indicateur de focus (vert) très visible sur le fond.
        self.assertGreaterEqual(_contraste("#35c759", "#0a100b"), 3.0)


class TestPagesServies(unittest.IsolatedAsyncioTestCase):
    ENV = {
        "DISCORD_CLIENT_ID": "123456789012345678",
        "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
        "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
        "PUBLIC_BASE_URL": "https://boukibot.example.com",
        "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
    }
    PAGES = (
        ("/", "boukibot.example.com"),                 # public
        ("/", "admin-boukibot.example.com"),           # dashboard
        ("/confidentialite", "boukibot.example.com"),
        ("/mentions-legales", "boukibot.example.com"),
        ("/conditions", "admin-boukibot.example.com"),
    )

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        app = d.creer_app(bot=None, db_handler=None, env=self.ENV)
        # Session valide : sans elle, l'admin redirige vers Discord.
        app["sessions"]["session-test"] = {
            "user": {"id": "987654321098765432"}, "guilds": [],
            "csrf": "jeton", "expires": time.time() + 3600,
            "auth_time": time.time(),
        }
        self.cookie = "boukibot_session=" + d.signer_session(
            "session-test", self.ENV["SESSION_SECRET"])
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def get(self, chemin, hote):
        entetes = {"Host": hote}
        if hote.startswith("admin-"):
            entetes["Cookie"] = self.cookie
        reponse = await self.client.get(
            chemin, headers=entetes, allow_redirects=False)
        self.assertEqual(reponse.status, 200, (chemin, hote))
        return await reponse.text()

    async def test_socle_commun_toutes_pages(self):
        for chemin, hote in self.PAGES:
            texte = await self.get(chemin, hote)
            with self.subTest(chemin=chemin, hote=hote):
                self.assertIn('<html lang="fr">', texte)
                self.assertIn('class="lien-evitement" href="#contenu"',
                              texte)
                self.assertIn('<main id="contenu"', texte)
                self.assertIn('class="bouton-info"', texte)
                for lien in ("/confidentialite", "/mentions-legales",
                             "/conditions"):
                    self.assertIn(f'href="{lien}"', texte)
                # Aucun sound design, aucun bouton son.
                self.assertNotIn("interrupteur-son", texte)
                self.assertNotIn("Sons :", texte)
                self.assertNotIn("son.js", texte)
                # Même footer partout.
                self.assertIn('class="bouton-info-panneau"', texte)
                self.assertIn('aria-label="Informations', texte)
                # Footer minimal : marque, liens légaux, statut.
                self.assertIn('href="/statut', texte)
                self.assertIn('href="/statut"', texte)
                self.assertNotIn("À COMPLÉTER", texte)
                self.assertNotIn("Point à valider", texte)
                # Aucune ressource externe (CDN, police, script tiers).
                self.assertNotIn('<link rel="stylesheet" href="http',
                                 texte)
                self.assertNotIn('<script src="http', texte)

    async def test_pages_legales_contenu(self):
        confidentialite = await self.get("/confidentialite",
                                         "boukibot.example.com")
        self.assertIn("Bryan_Drouet", confidentialite)
        self.assertIn("pseudonymisation", confidentialite.lower())
        self.assertIn("HMAC", confidentialite)
        self.assertIn("logs", confidentialite.lower())
        self.assertIn("OVHcloud", confidentialite)
        self.assertNotIn("@", confidentialite)

        mentions = await self.get("/mentions-legales",
                                  "boukibot.example.com")
        self.assertIn("Bryan_Drouet", mentions)
        self.assertIn("OVHcloud, 2 rue Kellermann, 59100 Roubaix, France",
                      mentions)
        self.assertIn("1007", mentions)
        self.assertIn("aucune adresse personnelle", mentions)
        self.assertIn("HMAC", mentions)
        self.assertNotIn("@", mentions)

        conditions = await self.get("/conditions",
                                    "admin-boukibot.example.com")
        self.assertIn("Bryan_Drouet", conditions)
        self.assertIn("HMAC", conditions)
        self.assertNotIn("@", conditions)

    async def test_dashboard_aria_et_labels(self):
        texte = await self.get("/", "admin-boukibot.example.com")
        self.assertIn('role="tablist"', texte)
        self.assertIn('role="tab"', texte)
        self.assertIn('aria-selected="true"', texte)
        self.assertIn('aria-controls="onglet-configuration"', texte)
        self.assertIn('role="tabpanel"', texte)
        self.assertIn('aria-labelledby="onglet-btn-configuration"', texte)
        self.assertIn('id="cfg-mode-etiquette"', texte)
        self.assertIn('id="cfg-mode"', texte)
        self.assertIn('id="cfg-mode-aide"', texte)
        self.assertIn('id="mes-donnees-serveur-etiquette"', texte)
        self.assertIn('<label for="annonce-message">', texte)
        self.assertIn('scope="col"', texte)
        self.assertIn("<caption", texte)
        self.assertIn('id="message" class="toast-conteneur"', texte)
        self.assertIn('id="chargement" class="etat-chargement" '
                      'role="status"', texte)
        self.assertIn('aria-live="polite"', texte)

    async def test_texte_principal_secondaire_une_ligne(self):
        # Modèle Bryan : principal clair, secondaire d'une ligne max.
        for css in (d._CSS, d._CSS_PUBLIC, d._CSS_LEGAL):
            self.assertIn(".texte-principal", css)
            self.assertIn(".texte-secondaire", css)
            self.assertIn("text-overflow:ellipsis", css)
            self.assertIn("white-space:nowrap", css)
        self.assertIn("form label", d._CSS)
        self.assertIn("color:var(--texte)", d._CSS)

        public = await self.get("/", "boukibot.example.com")
        self.assertIn('class="accroche texte-secondaire"', public)
        self.assertIn("Banque, boutique et jeux. Créé au Boukistan.",
                      public)
        self.assertIn('class="texte-secondaire"', public)
        self.assertIn("grid-template-columns:auto minmax(0,1fr) auto",
                      d._CSS_PUBLIC)

        admin = await self.get("/", "admin-boukibot.example.com")
        self.assertIn('class="muet texte-secondaire" id="cfg-mode-aide"',
                      admin)
        self.assertIn("Normal : MP. RP : serveur uniquement.", admin)
        self.assertIn('class="texte-principal"', admin)

        # Secondaires traduits assez courts pour une ligne en 390 px,
        # parité des 13 catalogues conservée.
        cles = (
            "web.public.hero_accroche", "web.public.commandes_intro",
            "web.public.opensource_texte", "web.statut.latence_vide",
            "web.admin.connexion_texte", "web.admin.mes_donnees_aide",
            "web.admin.presence_aide", "web.config.mode_aide",
            "web.admin.annonce_aide", "web.admin.modules_aide",
            "web.admin.compte_brouillon", "web.admin.sous_titre",
            "web.public.commande.admin_apercu",
        )
        catalogues = []
        for chemin in sorted(glob.glob(os.path.join(
                os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__))), "locales", "*.json"))):
            with open(chemin, encoding="utf-8") as fichier:
                catalogues.append((chemin, json.load(fichier)))
        self.assertEqual(len(catalogues), 13)
        self.assertTrue(all(set(c) == set(catalogues[0][1])
                            for _, c in catalogues))
        for chemin, catalogue in catalogues:
            for cle in cles:
                self.assertLessEqual(len(catalogue[cle]), 46,
                                     (chemin, cle, catalogue[cle]))

    async def test_css_partage_motion_et_accessibilite(self):
        feuilles = (
            await self.get("/static/public.css", "boukibot.example.com"),
            await self.get("/static/app.css", "admin-boukibot.example.com"),
            await self.get("/static/legal.css", "boukibot.example.com"),
            await self.get("/static/legal.css",
                           "admin-boukibot.example.com"),
        )
        for css in feuilles:
            # Même base de design system dans les trois feuilles.
            self.assertIn("--fond:#0a100b", css)
            self.assertIn("--vert:#35c759", css)
            self.assertIn("--vert-clair:#6fe08a", css)
            self.assertIn("--panneau:#111a12", css)
            self.assertIn("--rouge:#ff6b5e", css)
            self.assertIn("[hidden]{display:none!important}", css)
            self.assertIn("--bord-fort:#6f9a72", css)
            self.assertIn(".lien-evitement", css)
            self.assertIn(":focus-visible", css)
            self.assertIn("--cible:44px", css)
            self.assertIn("min-height:var(--cible)", css)
            # Espacements/rayons/typo en variables, gaps flex/grid.
            self.assertIn("--espace-4:1rem", css)
            self.assertIn("--rayon-rond:999px", css)
            self.assertIn("gap:var(--espace-", css)
            self.assertNotRegex(css, r"gap:\.\d+rem")
            self.assertIn("@media (prefers-reduced-motion:reduce)", css)
            self.assertIn("animation:none!important", css)
            self.assertNotIn("url(", css)  # aucun asset externe

    async def test_js_dashboard_retours(self):
        js = await self.get("/static/app.js", "admin-boukibot.example.com")
        self.assertNotIn("AudioContext", js)
        self.assertNotIn("SonsBoukiBot", js)
        self.assertIn('"alert"', js)       # erreurs annoncées
        self.assertIn("ArrowRight", js)    # onglets au clavier
        self.assertIn("ArrowDown", js)     # sidebar verticale
        self.assertIn("aria-invalid", js)  # erreurs de formulaire
        self.assertIn("confirmer(", js)    # confirmation maison
        self.assertNotRegex(js, r"(?<![\w.])confirm\(")
        self.assertNotRegex(js, r"(?<![\w.])alert\(")
        # textContent partout : aucune injection HTML possible.
        self.assertNotRegex(js, r"\.innerHTML\s*=")


    async def test_page_publique_courte(self):
        texte = await self.get("/", "boukibot.example.com")
        # Page courte : hero bref, points essentiels, pas de bento.
        self.assertIn("Créé au Boukistan.", texte)
        self.assertNotIn("République du Boukistan", texte)
        self.assertNotIn('class="bento"', texte)
        self.assertLess(len(texte.encode()), 14000)
        # Accueil simplifié : ni cartes fonctionnalités, ni section
        # panel en doublon ; héros, open source, commandes.
        self.assertNotIn('class="fonction', texte)
        self.assertNotIn('id="fonctionnalites"', texte)
        self.assertNotIn('id="panel"', texte)
        self.assertNotIn('apercu-placeholder', texte)
        self.assertNotIn("Aperçu à venir", texte)
        for titre in ("Banque et salaires", "Boutique du serveur",
                      "Jeux et crime", "À ta façon",
                      "Tout se règle depuis le panel"):
            self.assertNotIn(titre, texte)
        self.assertIn("Open source, modifiable librement", texte)
        # En-tête simple : pas d'ancres de navigation, bouton
        # « Connexion » accueillant en haut à droite.
        self.assertNotIn('href="#fonctionnalites"', texte)
        self.assertNotIn('href="#panel"', texte)
        self.assertIn('class="bouton secondaire bouton-gerants"',
                      texte)
        # Vraies commandes et vrai lien d'invitation.
        for commande in ("/banque solde", "/boutique catalogue", "/work",
                         "/crime", "/blackjack", "/roulette",
                         "/leaderboard", "/salaire recolter",
                         "/config serveur", "/donnees exporter"):
            self.assertIn(commande, texte)
        self.assertIn("client_id=", texte)
        self.assertIn("client_id=0000000000000000000",
                      d.lien_invitation({}))
        # Commandes : recherche simple + liste regroupée, sans JS ok.
        self.assertIn('id="saisie-commande"', texte)
        self.assertIn('type="search"', texte)
        self.assertIn('id="liste-commandes"', texte)
        self.assertNotIn('class="chip"', texte)
        self.assertIn('id="mc"', texte)
        self.assertNotIn('class="sim-discord"', texte)
        self.assertNotIn('id="recherche-commande"', texte)
        self.assertNotIn("data-filtre", texte)
        self.assertNotIn("perso-nom", texte)
        self.assertNotIn("Essaie", texte)
        self.assertRegex(texte, r'<script src="/static/public\.js\?v=[0-9a-f]{12}" defer></script>')
        # Aucun contact inventé, aucun bandeau cookies.
        self.assertNotIn("mailto:", texte)
        self.assertNotIn("@", texte)
        self.assertNotIn("cookie", texte.lower())

    async def test_js_public_et_routage_hote(self):
        js = await self.get("/static/public.js", "boukibot.example.com")
        self.assertIn("saisie-commande", js)
        self.assertIn("liste-commandes", js)
        self.assertIn("li.hidden", js)
        self.assertNotIn("perso-", js)
        self.assertIn("textContent", js)
        self.assertNotRegex(js, r"\.innerHTML\s*=")
        # Seuls appels réseau publics : état de session, déconnexion
        # auprès de l'hôte admin et détails des commandes (modal).
        self.assertEqual(js.count("fetch("), 3)
        self.assertIn("/api/session", js)
        self.assertIn("/commandes.json", js)
        reponse = await self.client.get(
            "/static/public.js",
            headers={"Host": "admin-boukibot.example.com"},
            allow_redirects=False)
        self.assertEqual(reponse.status, 404)

    async def test_dashboard_sidebar(self):
        texte = await self.get("/", "admin-boukibot.example.com")
        self.assertIn('class="disposition"', texte)
        # Nav modules persistante, sans burger, hors vue serveur.
        self.assertIn('id="barre-modules"', texte)
        self.assertNotIn('id="btn-menu-modules"', texte)
        self.assertIn('class="panneaux"', texte)
        css = await self.get("/static/app.css", "admin-boukibot.example.com")
        self.assertIn(".disposition", css)
        self.assertIn("flex-direction:column", css)
        self.assertIn("label.case input:checked", css)  # interrupteurs

    async def test_cache_statique_versionne_et_gzip(self):
        # URL versionnée : cache immutable ; gzip si accepté ; ETag/304.
        page = await self.get("/", "boukibot.example.com")
        url = re.search(r'href="(/static/public\.css\?v=[0-9a-f]{12})"',
                        page).group(1)
        reponse = await self.client.get(
            url, headers={"Host": "boukibot.example.com",
                          "Accept-Encoding": "gzip"},
            allow_redirects=False, auto_decompress=False)
        self.assertEqual(reponse.status, 200)
        self.assertIn("immutable", reponse.headers["Cache-Control"])
        self.assertEqual(reponse.headers.get("Content-Encoding"), "gzip")
        etag = reponse.headers["ETag"]
        await reponse.read()
        reponse = await self.client.get(
            url, headers={"Host": "boukibot.example.com",
                          "If-None-Match": etag},
            allow_redirects=False)
        self.assertEqual(reponse.status, 304)

    def test_aucune_adresse_personnelle(self):
        # Seule l'adresse publique de l'hébergeur figure dans les textes.
        for corps in (d._corps_confidentialite(),
                      d._corps_mentions_legales(),
                      d._corps_conditions()):
            for adresse in re.findall(r"\d+ rue [^<,]+", corps):
                self.assertEqual(adresse, "2 rue Kellermann")


if __name__ == "__main__":
    unittest.main()
