import discord
from discord.ext import tasks
import json
import os
import aiohttp

TOKEN = os.environ.get("BOT_TOKEN")

intents = discord.Intents.default()
intents.guilds = True

bot = discord.Client(intents=intents)

def load_data():
    with open("channels.json", "r", encoding="utf-8") as f:
        return json.load(f)

def load_font():
    with open("font.json", "r", encoding="utf-8") as f:
        return json.load(f)

# Convertir un texte en utilisant la font perso
def stylize(text, font_map):
    result = ""
    for char in text.lower():
        if char in font_map:
            result += font_map[char]
        else:
            result += char
    return result

# Récupérer nom du serveur via l'invite
_session = None

async def get_server_name(invite_link):
    global _session
    invite_code = invite_link.split("/")[-1]
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
    async with _session.get(f"https://discord.com/api/v10/invites/{invite_code}?with_counts=true") as resp:
        if resp.status == 200:
            data = await resp.json()
            return data["guild"]["name"]
        print(f"[ERREUR] Invite HTTP {resp.status}")
        return None

@tasks.loop(minutes=1)
async def update_channel_names():
    print("[INFO] Mise à jour des noms de channels...")
    data = load_data()
    font_map = load_font()
    for entry in data["channels"]:
        channel_id = entry["channel_id"]
        invite_link = entry["invite_link"]
        type_ = entry["type"]

        channel = bot.get_channel(channel_id)
        if channel is None:
            print("[WARN] Channel introuvable.")
            continue

        server_name = await get_server_name(invite_link)
        if server_name is None:
            continue

        styled_name = stylize(server_name, font_map)
        if type_ == "ambassade":
            final_name = f"🏛・{styled_name}"
        elif type_ == "organisation":
            final_name = f"🌍・{styled_name}"
        else:
            print(f"[WARN] Type inconnu {type_}")
            continue

        if channel.name == final_name:
            continue  # déjà à jour : éviter un appel API et le rate-limit
        try:
            await channel.edit(name=final_name)
            print("[OK] Channel renommé.")
        except Exception as e:
            print(f"[ERREUR] Renommage : {type(e).__name__}")

@bot.event
async def on_ready():
    print("✅ Connecté.")
    update_channel_names.start()

if not TOKEN:
    raise SystemExit("Variable d'environnement BOT_TOKEN manquante (voir .env.example).")
bot.run(TOKEN)
