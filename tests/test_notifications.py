"""Notifications empilées façon bingo et sessions sans fausse expiration."""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

ENV = {
    "DISCORD_CLIENT_ID": "123456789012345678",
    "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
    "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
    "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
}


class TestNotifications(unittest.TestCase):
    def test_toasts_empiles_types_progression(self):
        js = d._JS
        self.assertIn("toast-conteneur", d._CSS)
        self.assertIn("toast-progression", js)
        self.assertIn("visibles.length - 4", js)
        for genre in ("succes", "erreur", "attention"):
            self.assertIn(genre, js)
        self.assertIn("mouseenter", js)  # pause au survol
        self.assertIn("focusin", js)     # pause au focus
        self.assertIn("texte-secondaire", js)

    def test_pas_de_toast_info_de_routine(self):
        # Erreurs, warnings et succès d'action seulement : pas de
        # chargement, brouillon restauré ni déconnexion en toast.
        js = d._JS
        for inutile in ("Chargement du serveur…", "Brouillon restauré",
                        "Tu es déconnecté.", 'info: "i"',
                        'T("Info", "Info")'):
            self.assertNotIn(inutile, js)
        # Reconnexion et choix de serveur requis : warnings gardés.
        self.assertIn("reconnexion…", js)
        self.assertIn('"attention");', js)
        self.assertIn("Connexion rétablie.", js)
        # Succès d'action utilisateur gardés.
        for utile in ("Configuration enregistrée.", "Item supprimé.",
                      "Annonce publiée"):
            self.assertIn(utile, js)

    def test_clic_affiche_notification_en_grand(self):
        js, css = d._JS, d._CSS
        self.assertIn(".toast.agrandie .toast-texte", css)
        self.assertIn("white-space:normal", css)
        self.assertIn('classList.toggle("agrandie")', js)
        self.assertIn("aria-expanded", js)
        # Croix : ferme sans agrandir.
        self.assertIn('e.target.closest(".toast-fermer")', js)
        # Minuteurs en pause tant qu'agrandie, clavier géré.
        self.assertIn('classList.contains("agrandie")', js)
        self.assertIn('"Escape"', js)
        self.assertIn("toast.tabIndex = 0", js)

    def test_401_sans_connexion_pas_de_toast_expire(self):
        # Le premier /api/me sans session ne doit pas afficher
        # « Ta session a expiré » : seulement si on était connecté.
        self.assertEqual(
            d._JS.count("reponse.status === 401 && etat.csrf"), 2)


class TestSessionRedeploiement(unittest.TestCase):
    def test_session_creee_par_autre_conteneur_relue(self):
        # Session absente de la mémoire mais présente dans le fichier
        # partagé (créée par l'ancien conteneur) : retrouvée.
        session = {
            "user": {"id": "987654321098765432"}, "guilds": [],
            "csrf": "jeton", "expires": time.time() + 3600,
            "auth_time": time.time(),
        }
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "sessions.json")
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump({d._empreinte_session("sid"): session}, f)
            app = {"sessions": {}, "sessions_path": chemin,
                   "sessions_revoquees": set(), "oauth_states": {},
                   "env": ENV}

            class Req:
                pass
            req = Req()
            req.app = app
            req.cookies = {"boukibot_session": d.signer_session(
                "sid", ENV["SESSION_SECRET"])}
            trouvee = d._session(req)
            self.assertIsNotNone(trouvee)
            self.assertEqual(trouvee["csrf"], "jeton")


if __name__ == "__main__":
    unittest.main()
