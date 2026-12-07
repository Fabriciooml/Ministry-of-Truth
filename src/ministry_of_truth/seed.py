from __future__ import annotations

import asyncio

from python_components import Component

from .config import Settings
from .crypto import Crypto
from .security import hash_password
from .store import Store

HOLIDAYS_URL = (
    "https://calendar.google.com/calendar/ical/"
    "pt-br.brazilian%23holiday%40group.v.calendar.google.com/public/basic.ics"
)

GROUPS: list[tuple[str, str, int]] = [
    ("local_national", "Local & National", 6),
    ("politics", "Politics", 6),
    ("international", "International", 6),
    ("tech", "Tech", 6),
    ("science", "Science", 6),
    ("games", "Games", 6),
    ("free_games", "Free Games", 5),
]

# (name, url, group, lang, max_items, max_age_days)
DEFAULT_FEEDS: list[tuple[str, str, str, str, int, int | None]] = [
    ("Estado de Minas", "https://www.em.com.br/feed", "local_national", "pt", 3, 2),
    ("G1", "https://g1.globo.com/rss/g1/", "local_national", "pt", 3, 2),
    (
        "Agência Brasil",
        "https://agenciabrasil.ebc.com.br/rss/ultimasnoticias/feed.xml",
        "local_national",
        "pt",
        3,
        2,
    ),
    ("ICL Notícias", "https://iclnoticias.com.br/feed/", "local_national", "pt", 3, 2),
    ("Intercept Brasil", "https://www.intercept.com.br/feed/", "politics", "pt", 3, 3),
    ("The Intercept", "https://theintercept.com/feed/?lang=en", "politics", "en", 3, 3),
    ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml", "international", "en", 3, 2),
    ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml", "international", "en", 3, 2),
    ("Hacker News", "https://news.ycombinator.com/rss", "tech", "en", 3, 2),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index", "tech", "en", 3, 3),
    ("The Verge", "https://www.theverge.com/rss/index.xml", "tech", "en", 3, 3),
    ("Diolinux", "https://diolinux.com.br/feed", "tech", "pt", 3, 3),
    (
        "Awesome Selfhosted",
        "https://www.trackawesomelist.com/awesome-selfhosted/awesome-selfhosted/rss.xml",
        "tech",
        "en",
        3,
        7,
    ),
    ("Pesquisa FAPESP", "https://revistapesquisa.fapesp.br/feed/", "science", "pt", 3, 14),
    ("Jornal da USP", "https://jornal.usp.br/feed/", "science", "pt", 3, 14),
    ("NASA", "https://www.nasa.gov/feed/", "science", "en", 3, 14),
    ("Quanta", "https://www.quantamagazine.org/feed/", "science", "en", 3, 14),
    ("Ars Science", "https://feeds.arstechnica.com/arstechnica/science", "science", "en", 3, 14),
    ("IGN", "https://feeds.ign.com/ign/all", "games", "en", 3, 3),
    ("PC Gamer", "https://www.pcgamer.com/rss/", "games", "en", 3, 3),
    ("Kotaku", "https://kotaku.com/rss", "games", "en", 3, 3),
    ("Eurogamer", "https://www.eurogamer.net/feed", "games", "en", 3, 3),
    ("IGN Brasil", "https://br.ign.com/feed.xml", "games", "pt", 3, 3),
    ("Adrenaline", "https://www.adrenaline.com.br/feed/", "games", "pt", 3, 3),
    (
        "Free Games Finders",
        "https://steamcommunity.com/groups/freegamesfinders/rss/",
        "free_games",
        "en",
        5,
        7,
    ),
]

# (name, url, description, lang): position follows list order; pt first.
DEFAULT_GAMES: list[tuple[str, str, str, str]] = [
    (
        "Termo",
        "https://term.ooo/",
        "Uma palavra. Seis tentativas. O Partido já sabe a resposta.",
        "pt",
    ),
    (
        "Dueto",
        "https://term.ooo/2/",
        "Duas palavras, uma só verdade. Duplopensar é obrigatório.",
        "pt",
    ),
    (
        "Quarteto",
        "https://term.ooo/4/",
        "Quatro palavras simultâneas. A mente disciplinada não se confunde.",
        "pt",
    ),
    (
        "Conexo",
        "https://conexo.ws/",
        "Dezesseis palavras, quatro grupos. Toda conexão é aprovada pelo Ministério.",
        "pt",
    ),
    (
        "Contexto",
        "https://contexto.me/",
        "A palavra certa está próxima. A Polícia do Pensamento também.",
        "pt",
    ),
    (
        "Palavras Cruzadas",
        "https://www.coquetel.com.br/jogos/palavras-cruzadas",
        "Cruzadinha oficial. Respostas fora da Novafala serão corrigidas.",
        "pt",
    ),
    (
        "WaPo Mini",
        "https://games.washingtonpost.com/games/daily-crossword-mini",
        "Five minutes of approved vocabulary. Unapproved words will not fit.",
        "en",
    ),
    (
        "Wordle",
        "https://www.nytimes.com/games/wordle/index.html",
        "Five letters. Six attempts. Failure will be recorded.",
        "en",
    ),
    (
        "Connections",
        "https://www.nytimes.com/games/connections",
        "Sixteen words, four groups. Find the links before they find you.",
        "en",
    ),
    (
        "Globle",
        "https://globle-game.com/",
        "Locate the mystery nation. Oceania has always been at war with it.",
        "en",
    ),
]

SECTION_ORDER = ["weather", "agenda", "games", "releases", "status", "news"]


async def seed_defaults(store: Store, crypto: Crypto, settings: Settings) -> bool:
    if await store.get_setting("seeded"):
        return False
    await store.set_setting("weather_lat", "-19.92606067940352")
    await store.set_setting("weather_lon", "-43.93716420462957")
    await store.set_setting("weather_label", "Belo Horizonte")
    await store.set_setting("generate_hour", "4")
    await store.set_setting("generate_minute", "30")
    await store.set_json("blocked_domains", [])
    await store.set_json("calendar_allowed_hosts", ["calendar.google.com"])
    await store.set_setting(
        "password_hash", await asyncio.to_thread(hash_password, settings.admin_seed_password)
    )
    for position, name in enumerate(SECTION_ORDER, start=1):
        await store.set_section(name, position, True)
    for feed in DEFAULT_FEEDS:
        await store.add_feed(*feed)
    await store.add_calendar("Feriados", "#0d9488", crypto.encrypt(HOLIDAYS_URL))
    await store.set_setting("seeded", "1")
    return True


async def seed_games(store: Store) -> bool:
    """Seed the daily games once. Runs apart from seed_defaults so databases seeded before
    games existed also get them: the section goes right after agenda, later ones shift down."""
    if await store.get_setting("games_seeded"):
        return False
    sections = await store.list_sections()
    if "games" not in {s.name for s in sections}:
        agenda = next((s for s in sections if s.name == "agenda"), None)
        if agenda is not None:
            position = agenda.position + 1
        else:
            position = max((s.position for s in sections), default=0) + 1
        for s in sections:
            if s.position >= position:
                await store.set_section(s.name, min(s.position + 1, 99), s.enabled)
        await store.set_section("games", position, True)
    # Each add_game commits on its own, so a crash mid-loop leaves some rows behind:
    # skip those instead of tripping the unique url constraint on the next start.
    existing = {g.url for g in await store.list_games()}
    for position, (name, url, description, lang) in enumerate(DEFAULT_GAMES, start=1):
        if url not in existing:
            await store.add_game(name, url, description, lang, position)
    await store.set_setting("games_seeded", "1")
    return True


class Seeder(Component):
    """Seeds defaults on first start, before anything that reads settings."""

    store: Store  # injected by the System

    def __init__(self, crypto: Crypto, settings: Settings) -> None:
        super().__init__()
        self.crypto, self.settings = crypto, settings
        self.using(["store"])

    async def start(self) -> None:
        await seed_defaults(self.store, self.crypto, self.settings)
        await seed_games(self.store)

    def shutdown(self) -> None:
        return None
