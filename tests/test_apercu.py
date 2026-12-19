"""/admin apercu : aperçus génériques réservés aux gérants.

Contenu fictif et banal (Pierre Durand, Jean-Michel…), aucune
donnée lue ou écrite, avatar à initiales généré.
"""
import json
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import apercu
import presentation as p

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANGUES = ("fr", "en", "es", "de", "pt", "it", "nl", "pl", "ru",
           "ja", "ko", "zh", "ar")


def utilisateur(admin=False, manage=False, roles=()):
    return SimpleNamespace(
        guild_permissions=SimpleNamespace(
            administrator=admin, manage_guild=manage),
        roles=[SimpleNamespace(name=nom, id=i + 1)
               for i, nom in enumerate(roles)])


def texte_embed(embed):
    morceaux = [embed.title or "", embed.description or "",
                embed.author.name or "", embed.footer.text or ""]
    for champ in embed.fields:
        morceaux += [champ.name, champ.value]
    return "\n".join(morceaux)


class TestAcces(unittest.TestCase):
    def test_non_admin_refuse(self):
        self.assertFalse(apercu.peut_gerer(utilisateur(), {}))
        self.assertFalse(apercu.peut_gerer(
            utilisateur(roles=("Membre",)), {"role_gerant": "Gérant"}))
        self.assertFalse(apercu.peut_gerer(None, {}))

    def test_admin_manage_et_role_gerant_acceptes(self):
        self.assertTrue(apercu.peut_gerer(utilisateur(admin=True), {}))
        self.assertTrue(apercu.peut_gerer(utilisateur(manage=True), {}))
        self.assertTrue(apercu.peut_gerer(
            utilisateur(roles=("Gérant",)), {"role_gerant": "Gérant"}))


class TestContenu(unittest.TestCase):
    def setUp(self):
        p.set_contexte_serveur({})

    def tearDown(self):
        p.set_contexte_serveur({})

    def test_solde_generique(self):
        embed = apercu.embed_apercu("solde", {"nom_serveur": "Boukistan"})
        texte = texte_embed(embed)
        self.assertIn("Pierre Durand", texte)
        self.assertIn("1", texte)
        self.assertIn("250", texte.replace("\u202f", " "))
        self.assertIn("8", texte)
        self.assertIn("9", texte)
        self.assertIn("Aperçu de démonstration", texte)
        self.assertIn("Mon serveur", texte)
        self.assertNotIn("Boukistan", texte)
        self.assertIn("ui-avatars.com", embed.author.icon_url)

    def test_leaderboard_logique(self):
        embed = apercu.embed_apercu(
            "leaderboard", {"nom_serveur": "Boukistan"})
        texte = texte_embed(embed)
        for nom in ("Pierre Durand", "Jean-Michel", "Marie Martin",
                    "Jean-Louis", "Sophie Bernard"):
            self.assertIn(nom, texte)
        positions = [texte.index(nom) for nom in (
            "Pierre Durand", "Jean-Michel", "Marie Martin",
            "Jean-Louis", "Sophie Bernard")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Mon serveur Leaderboard", texte)
        self.assertIn("Page 1/1", texte)
        self.assertNotIn("Boukistan", texte)
        self.assertNotIn("Joueur", texte)

    def test_boutique_generique(self):
        embed = apercu.embed_apercu("boutique", {})
        texte = texte_embed(embed)
        for item in ("Rôle VIP", "Pseudo coloré", "Badge exclusif",
                     "Salon privé", "Multiplicateur x2"):
            self.assertIn(item, texte)
        self.assertIn("/boutique catalogue", texte)
        self.assertIn("Aperçu de démonstration", texte)

    def test_blackjack_generique(self):
        embed = apercu.embed_apercu("blackjack", {})
        texte = texte_embed(embed)
        for attendu in ("Blackjack", "Pierre Durand", "19", "17",
                        "Aperçu de démonstration"):
            self.assertIn(attendu, texte)
        self.assertNotIn("Boukistan", texte)

    def test_type_inconnu(self):
        with self.assertRaises(ValueError):
            apercu.embed_apercu("autre", {})

    def test_aucune_ecriture(self):
        # Le module ne doit toucher ni base ni fichiers de données.
        with open(os.path.join(RACINE, "apercu.py"),
                  encoding="utf-8") as f:
            source = f.read()
        for interdit in ("database", "overwrite_json", "open(",
                         "set_config", "requests"):
            self.assertNotIn(interdit, source)


class TestI18n(unittest.TestCase):
    def test_parite_et_cles_apercu(self):
        catalogues = {}
        for langue in LANGUES:
            with open(os.path.join(RACINE, "locales", langue + ".json"),
                      encoding="utf-8") as f:
                catalogues[langue] = json.load(f)
        reference = set(catalogues["fr"])
        for langue in LANGUES:
            self.assertEqual(set(catalogues[langue]), reference, langue)
        for cle in ("core.apercu.demonstration",
                    "core.apercu.mon_serveur",
                    "core.apercu.admin_requis",
                    "web.public.commande.admin_apercu",
                    "core.apercu.blackjack_mise",
                    "web.public.commande_detail.admin_apercu"):
            for langue in LANGUES:
                self.assertTrue(catalogues[langue][cle].strip(),
                                (langue, cle))


if __name__ == "__main__":
    unittest.main()
