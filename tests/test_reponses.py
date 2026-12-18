"""Attribution slash publique et réponse toujours garantie.

Le message d'origine de l'interaction n'est plus supprimé : le
premier envoi devient la réponse, préfixé de qui a lancé la
commande. Éphémères inchangés (ils ne passent pas par ici).
"""
import asyncio
import math
import os
import unittest

import reponses
from reponses import (SalonReponseInteraction, attribution,
                      executer_slash_public, latence_ms,
                      repondre_erreur)

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ATTRIBUTION = attribution("<@42>", "banque solde")


class _Reponse:
    def __init__(self, fait=False):
        self.fait = fait
        self.envois = []

    def is_done(self):
        return self.fait

    async def send_message(self, texte, ephemeral=False):
        if self.fait:
            raise RuntimeError("déjà répondu")
        self.fait = True
        self.envois.append((texte, ephemeral))


class _Followup:
    def __init__(self, echoue=False):
        self.echoue = echoue
        self.envois = []

    async def send(self, contenu=None, wait=False, ephemeral=False,
                   **kwargs):
        if self.echoue:
            raise RuntimeError("token expiré")
        self.envois.append((contenu, wait, ephemeral, kwargs))
        return ("followup", contenu)


class _Interaction:
    def __init__(self, edit_echoue=False, followup_echoue=False):
        self.response = _Reponse(fait=True)  # déjà différée
        self.followup = _Followup(echoue=followup_echoue)
        self.edit_echoue = edit_echoue
        self.editions = []
        self.suppressions = 0

    async def edit_original_response(self, **kwargs):
        if self.edit_echoue:
            raise RuntimeError("édition refusée")
        self.editions.append(kwargs)
        return ("origine", kwargs)

    async def original_response(self):
        return ("message-origine",)

    async def delete_original_response(self):
        self.suppressions += 1


class _Salon:
    id = 123

    def __init__(self):
        self.envois = []

    async def send(self, contenu=None, **kwargs):
        self.envois.append((contenu, kwargs))
        return ("salon", contenu)


def _executer(interaction, salon, logique):
    return asyncio.run(executer_slash_public(
        interaction, salon, ATTRIBUTION, logique,
        texte_erreur="❌ Erreur.", texte_sans_reponse="✅ Fait.",
        mentions_autorisees="sans-ping"))


class TestAttribution(unittest.TestCase):
    def test_format(self):
        self.assertEqual(
            ATTRIBUTION,
            "-# 👤 <@42> a utilisé `/banque solde`")

    def test_latence_nan(self):
        self.assertIsNone(latence_ms(math.nan))
        self.assertIsNone(latence_ms(math.inf))
        self.assertIsNone(latence_ms(None))
        self.assertEqual(latence_ms(0.042), 42)


class TestSlashPublic(unittest.TestCase):
    def test_premier_envoi_devient_la_reponse_origine(self):
        interaction, salon = _Interaction(), _Salon()

        async def logique(proxy):
            message = await proxy.send(embed="embed-solde")
            self.assertEqual(message, ("message-origine",))

        _executer(interaction, salon, logique)
        self.assertEqual(interaction.suppressions, 0)
        self.assertEqual(salon.envois, [])
        self.assertEqual(len(interaction.editions), 1)
        edition = interaction.editions[0]
        self.assertEqual(edition["content"], ATTRIBUTION)
        self.assertEqual(edition["embeds"], ["embed-solde"])
        self.assertEqual(edition["allowed_mentions"], "sans-ping")

    def test_contenu_prefixe_et_suivants_en_followup(self):
        interaction, salon = _Interaction(), _Salon()

        async def logique(proxy):
            await proxy.send("Premier résultat")
            await proxy.send("Deuxième", embed="e2")

        _executer(interaction, salon, logique)
        self.assertEqual(
            interaction.editions[0]["content"],
            ATTRIBUTION + "\nPremier résultat")
        self.assertEqual(
            interaction.followup.envois,
            [("Deuxième", True, False, {"embed": "e2"})])
        self.assertEqual(salon.envois, [])

    def test_aucun_envoi_accuse_sur_origine(self):
        interaction, salon = _Interaction(), _Salon()

        async def logique(proxy):
            pass

        _executer(interaction, salon, logique)
        self.assertEqual(
            interaction.editions[0]["content"],
            ATTRIBUTION + "\n✅ Fait.")
        self.assertEqual(interaction.suppressions, 0)

    def test_erreur_avant_envoi_sur_origine(self):
        interaction, salon = _Interaction(), _Salon()

        async def logique(proxy):
            raise ValueError("boom")

        _executer(interaction, salon, logique)
        self.assertEqual(
            interaction.editions[0]["content"],
            ATTRIBUTION + "\n❌ Erreur.")
        self.assertEqual(interaction.followup.envois, [])

    def test_erreur_apres_envoi_ephemere_sans_ecraser(self):
        interaction, salon = _Interaction(), _Salon()

        async def logique(proxy):
            await proxy.send(embed="resultat")
            raise ValueError("boom")

        _executer(interaction, salon, logique)
        self.assertEqual(len(interaction.editions), 1)
        self.assertEqual(
            interaction.followup.envois,
            [("❌ Erreur.", False, True, {})])

    def test_kwarg_incompatible_origine_attribution_puis_followup(self):
        interaction, salon = _Interaction(), _Salon()

        async def logique(proxy):
            await proxy.send("Temporaire", delete_after=5)

        _executer(interaction, salon, logique)
        self.assertEqual(interaction.editions[0]["content"],
                         ATTRIBUTION)
        self.assertEqual(
            interaction.followup.envois[0][0], "Temporaire")
        self.assertEqual(
            interaction.followup.envois[0][3], {"delete_after": 5})

    def test_edition_refusee_repli_salon_prefixe(self):
        interaction = _Interaction(edit_echoue=True)
        salon = _Salon()

        async def logique(proxy):
            await proxy.send("Résultat")

        _executer(interaction, salon, logique)
        self.assertEqual(len(salon.envois), 1)
        self.assertEqual(salon.envois[0][0],
                         ATTRIBUTION + "\nRésultat")
        self.assertEqual(
            salon.envois[0][1]["allowed_mentions"], "sans-ping")

    def test_followup_expire_repli_salon(self):
        interaction = _Interaction(followup_echoue=True)
        salon = _Salon()

        async def logique(proxy):
            await proxy.send(embed="premier")
            await proxy.send("second")

        _executer(interaction, salon, logique)
        self.assertEqual(salon.envois, [("second", {})])

    def test_proxy_delegue_au_salon(self):
        salon = _Salon()
        proxy = SalonReponseInteraction(
            _Interaction(), salon, ATTRIBUTION)
        self.assertEqual(proxy.id, 123)
        self.assertEqual(proxy, salon)
        self.assertEqual(hash(proxy), hash(salon))


class TestRepondreErreur(unittest.TestCase):
    def test_pas_encore_repondu_direct_ephemere(self):
        interaction = _Interaction()
        interaction.response = _Reponse(fait=False)
        ok = asyncio.run(repondre_erreur(interaction, "❌"))
        self.assertTrue(ok)
        self.assertEqual(interaction.response.envois, [("❌", True)])

    def test_deja_repondu_followup_ephemere(self):
        interaction = _Interaction()
        ok = asyncio.run(repondre_erreur(interaction, "❌"))
        self.assertTrue(ok)
        self.assertEqual(
            interaction.followup.envois, [("❌", False, True, {})])

    def test_ne_leve_jamais(self):
        interaction = _Interaction(followup_echoue=True)
        interaction.response = _Reponse(fait=True)
        ok = asyncio.run(repondre_erreur(interaction, "❌"))
        self.assertFalse(ok)


class TestMainBranche(unittest.TestCase):
    """Gardes sur main.py : plus de suppression de l'origine dans
    _slash, attribution sur ping/statuts, latence protégée."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(RACINE, "main.py"),
                  encoding="utf-8") as f:
            cls.source = f.read()

    def test_plus_de_delete_original_dans_slash(self):
        debut = self.source.index("async def _slash")
        fin = self.source.index("@bot.tree.error")
        self.assertNotIn("delete_original_response",
                         self.source[debut:fin])
        self.assertIn("executer_slash_public",
                      self.source[debut:fin])
        self.assertIn("_attribution(interaction, nom)",
                      self.source[debut:fin])

    def test_ping_latence_protegee_et_attribution(self):
        self.assertNotIn("round(bot.latency", self.source)
        self.assertIn("latence_ms(bot.latency)", self.source)
        self.assertIn("_attribution(interaction, 'ping')",
                      self.source)
        self.assertIn('_attribution(interaction, "statuts")',
                      self.source)


if __name__ == "__main__":
    unittest.main()
