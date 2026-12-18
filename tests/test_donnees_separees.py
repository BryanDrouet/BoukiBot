"""Non-régression : volume de données monté sur le package code.

Bug production 18/12/2026 : ouverture des deux serveurs dans le
dashboard = « Base de données du serveur temporairement illisible »,
alors que session, liste et export RGPD fonctionnaient. Cause : le
volume boukibot-db monté sur /app/database masquait le code de
l'image ; database/__init__.py restait l'ancienne version du volume,
sans set_current_currency, donc _avec_base échouait avant même de
lire la base (saine et pseudonymisée).

Correctif : données dans BOUKIBOT_DATA_DIR (/app/donnees), volume
monté là, code database/ toujours celui de l'image.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)

BASE_PSEUDONYMISEE = {
    "userdata": [{
        "user_id": "u_" + "a" * 32, "cash": 120, "bank": "30",
        "items": "none", "used_items": "none", "last_work": "none",
    }],
    "variables": [], "items": [{}], "income_roles": [{}],
    "symbols": [{"name": "currency_symbol", "symbol_emoji": ":coin:"}],
}


class TestCompose(unittest.TestCase):
    def test_volume_jamais_sur_le_code(self):
        compose = pathlib.Path(RACINE, "docker-compose.yml").read_text(
            encoding="utf-8")
        self.assertIn("boukibot-db:/app/donnees", compose)
        self.assertNotIn("boukibot-db:/app/database", compose)
        self.assertIn("BOUKIBOT_DATA_DIR=/app/donnees", compose)


class TestOuvertureBasePseudonymisee(unittest.TestCase):
    def test_handler_lit_le_volume_hors_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            donnees = pathlib.Path(tmp, "donnees")
            (donnees / "guilds").mkdir(parents=True)
            # Format réel post-pseudonymisation, serveur historique
            # et serveur générique, plus le vieil __init__.py du
            # volume qui ne doit plus jamais être importé.
            (donnees / "database.json").write_text(
                json.dumps(BASE_PSEUDONYMISEE), encoding="utf-8")
            (donnees / "guilds" / "222222222222222222.json").write_text(
                json.dumps(BASE_PSEUDONYMISEE), encoding="utf-8")
            (donnees / "__init__.py").write_text(
                "raise RuntimeError('ancien code du volume')\n",
                encoding="utf-8")
            script = (
                "import database, json\n"
                "h = database.pythonboat_database_handler(None)\n"
                "for gid in ('111111111111111111',"
                " '222222222222222222'):\n"
                "    database.set_current_guild(gid)\n"
                "    database.set_current_currency({})\n"
                "    contenu = h._load_json()\n"
                "    assert contenu['userdata'][0]['cash'] == 120\n"
                "print('OK')\n")
            env = dict(os.environ, BOUKIBOT_DATA_DIR=str(donnees),
                       GUILD_ID="111111111111111111",
                       DATA_PSEUDONYM_SECRET="secret-de-test")
            resultat = subprocess.run(
                [sys.executable, "-c", script], cwd=RACINE, env=env,
                capture_output=True, text=True, timeout=60)
            self.assertEqual(resultat.returncode, 0, resultat.stderr)
            self.assertIn("OK", resultat.stdout)


if __name__ == "__main__":
    unittest.main()
