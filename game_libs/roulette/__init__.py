import random, discord, asyncio, datetime, sys, os ,logging
from babel.dates import format_datetime
from config import *
from presentation import harmoniser, timestamp_discord

sys.stdout.reconfigure(encoding='utf-8')
logger = logging.getLogger(f"{nom_bot}")
logger.setLevel(logging.INFO)
if not logger.handlers:
	handler = logging.StreamHandler(sys.stdout)
	handler.setFormatter(logging.Formatter('%(message)s'))
	logger.addHandler(handler)

os.makedirs("cache", exist_ok=True)
log_filename = datetime.datetime.now().strftime("cache/logs_%Y-%m-%d_%H-%M-%S.txt")
file_handler = logging.FileHandler(log_filename, encoding="utf-8")
file_handler.setLevel(logging.INFO)
file_handler.setFormatter(logging.Formatter('%(levelname)s  |  %(asctime)s\n%(message)s\n\n'))
logger = logging.getLogger(nom_bot)  # ou "discord_bot", selon ton code
logger.setLevel(logging.INFO)
if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
    logger.addHandler(file_handler)
discord_logger = logging.getLogger('discord')
discord_logger.setLevel(logging.INFO)
if not any(isinstance(h, logging.FileHandler) for h in discord_logger.handlers):
    discord_logger.addHandler(file_handler)
gateway_logger = logging.getLogger('discord.gateway')
gateway_logger.setLevel(logging.INFO)
if not any(isinstance(h, logging.FileHandler) for h in gateway_logger.handlers):
    gateway_logger.addHandler(file_handler)

def resultat_gagnant(space, result, slots):
    """La mise ``space`` gagne-t-elle sur le numéro ``result`` ?

    Vraies couleurs de la roulette européenne ; le 0 (vert) fait
    perdre couleur et parité. Avant, « noir » valait « pair » et
    gagnait sur 19 cases sur 37 avec un paiement x2 : espérance
    positive, donc inflationniste.
    """
    if space in ("noir", "rouge"):
        return slots.get(str(result)) == space
    if space in ("odd", "even"):
        numero = int(result)
        return numero != 0 and (numero % 2 == 1) == (space == "odd")
    return str(space) == str(result)


class roulette_discord_implementation:
    def __init__(self, bot, channel, currency_emoji):
        self.bot = bot
        self.channel = channel
        self.currency_symbol = currency_emoji
        self.slots = {
                      '0': 'green', '1': 'rouge', '2': 'noir', '3': 'rouge',
                      '4': 'noir', '5': 'rouge', '6': 'noir', '7': 'rouge',
                      '8': 'noir', '9': 'rouge', '10': 'noir', '11': 'noir',
                      '12': 'rouge', '13': 'noir', '14': 'rouge', '15': 'noir',
                      '16': 'rouge', '17': 'noir', '18': 'rouge', '19': 'rouge',
                      '20': 'noir', '21': 'rouge', '22': 'noir', '23': 'rouge',
                      '24': 'noir', '25': 'rouge', '26': 'noir', '27': 'rouge',
                      '28': 'noir', '29': 'noir', '30': 'rouge', '31': 'noir',
                      '32': 'rouge', '33': 'noir', '34': 'rouge', '35': 'noir',
                      '36': 'rouge',
                     }

    """
    Pas utilisé pour l'instant, mais peut-être utile si on veut permettre à plusieurs joueurs de jouer à la roulette en même temps.

    async def get_user_input(self, message):
        # On attend une réponse de la personne qui souhaite jouer
        answer = await self.bot.wait_for("message", check=lambda response: response.author == message.author)
        answer = answer.content
        # Nettoyer la réponse
        answer = answer.lower().strip()
        # On veut seulement "hit" ou "stand", rien d'autre
        if answer not in ["hit", "stand"]:
            return "none"
        return answer
    """

    async def play(self, bot, channel, username, user_pfp, bet, space, mention):
        self.bot = bot
        
        spaceType = "string"
        try:
            space = int(space)
            spaceType = "int"
        except:
            pass
        space = str(space).lower().strip()

        color = discord.Color.from_rgb(3, 169, 244)
        embed = discord.Embed(description=f"Tu mises {str(self.currency_symbol)} {bet} sur `{space}`.", color=color)
        embed.set_author(name=username, icon_url=user_pfp)
        embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')} | ÇA TOURNE ! ... Temps restant: 10 secondes", icon_url=BOT_ICON)
        await channel.send(embed=harmoniser(embed))

        await asyncio.sleep(10)

        win = lose = multiplicator = None

        if space in ["odd", "even", "noir", "rouge"]:
            multiplicator = 2
        else:
            # Plein : 35 contre 1 + mise rendue = 36 au total,
            # comme au casino (espérance -2,7 %, puits d'argent).
            multiplicator = 36

        result = random.choice(list(self.slots.keys()))
        result_prompt = f"La balle à attéri sur **{result} {self.slots[result]}** !\n\n"
        win = 1 if resultat_gagnant(space, result, self.slots) else 0

        if win:
            result_prompt += f"🎉  **CHAMPIOOONS**  🎉\n{mention} a gagné {str(self.currency_symbol)} {bet*multiplicator}\n-# {timestamp_discord(style='f')}"
        else:
            result_prompt += f"**Pas de gagnant :(**\n-# {timestamp_discord(style='f')}"

        await channel.send(result_prompt)

        return win, multiplicator
