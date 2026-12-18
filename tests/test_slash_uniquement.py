"""Slash uniquement : anciennes commandes texte jamais exécutées."""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d
import guild_config as g
os.environ.setdefault("BOT_TOKEN", "test")
from discord.ext.commands import AutoShardedBot
from unittest.mock import patch
with patch.object(AutoShardedBot, "run", lambda self, *a, **k: None):
    import main


def _message(contenu, auteur_id=42, salon_id=7):
    salon = MagicMock()
    salon.id = salon_id
    salon.send = AsyncMock()
    return SimpleNamespace(
        content=contenu,
        author=SimpleNamespace(id=auteur_id, bot=False),
        channel=salon, guild=None)


class TestSlashUniquement(unittest.TestCase):
    def setUp(self):
        main._RAPPELS_SLASH.clear()

    def test_rappel_court_anti_spam(self):
        message = _message("!balance")
        asyncio.run(main.on_message(message))
        message.channel.send.assert_awaited_once()
        texte = message.channel.send.await_args.args[0]
        self.assertIn("/help", texte)
        # Deuxième fois dans l'heure : silence, aucun spam.
        asyncio.run(main.on_message(_message("+work")))
        message.channel.send.assert_awaited_once()

    def test_inconnu_et_normal_silence(self):
        for contenu in ("!inconnue", "bonjour", "!", "+"):
            message = _message(contenu, auteur_id=99)
            asyncio.run(main.on_message(message))
            message.channel.send.assert_not_awaited()

    def test_aucune_mention_prefixe(self):
        self.assertNotIn("prefix", g.DEFAULTS)
        self.assertNotIn("cfg-prefix", d._page_html("BoukiBot", ""))
        self.assertNotIn("web.config.prefixe", d._CSS + d._JS)
        updates, erreur = d.valider_config({"prefix": "!"})
        self.assertIsNone(updates)
        self.assertIsNotNone(erreur)
        racine = os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))
        with open(os.path.join(racine, "README.md"),
                  encoding="utf-8") as f:
            readme = f.read()
        self.assertNotIn("préfixe", readme.lower())
        for code in ("fr", "en", "es", "de", "pt", "it", "nl", "pl",
                     "ru", "ja", "ko", "zh", "ar"):
            with open(os.path.join(racine, "locales", f"{code}.json"),
                      encoding="utf-8") as f:
                contenu = f.read()
            self.assertNotIn("web.config.prefixe", contenu, code)
            self.assertIn("core.commandes_slash_uniquement",
                          contenu, code)


if __name__ == "__main__":
    unittest.main()
