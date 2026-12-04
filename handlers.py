"""Telegram presentation and handlers; dependencies are supplied by the application."""

import html
import logging
import re
from typing import Optional
from urllib.parse import parse_qs, quote, urlparse

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultArticle, InputTextMessageContent, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from clients import MusicLinkClient

LOGGER = logging.getLogger(__name__)
MUSICLINK_PUBLIC_BASE = "https://musiclink.one"
ISRC_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}\d{7}$", re.IGNORECASE)
SEARCH_KEYBOARD = InlineKeyboardMarkup(
    [[InlineKeyboardButton("🔎 Search", switch_inline_query_current_chat=" ")]]
)


PLATFORM_LABELS = {
    "musiclink": "MusicLink",
    "spotify": "Spotify",
    "apple_music": "Apple Music",
    "youtube_music": "YouTube Music",
    "youtube": "YouTube",
    "amazon_music": "Amazon Music",
    "amazon_store": "Amazon Store",
    "deezer": "Deezer",
    "tidal": "TIDAL",
    "soundcloud": "SoundCloud",
    "yandex": "Yandex Music",
    "qobuz": "Qobuz",
    "pandora": "Pandora",
    "anghami": "Anghami",
    "audiomack": "Audiomack",
    "boomplay": "Boomplay",
    "napster": "Napster",
    "shazam": "Shazam",
    "jiosaavn": "JioSaavn",
    "bandcamp": "Bandcamp",
    "audius": "Audius",
}


def normalize_country(language_code: Optional[str]) -> str:
    if not language_code:
        return "US"
    parts = language_code.replace("_", "-").split("-")
    if len(parts) >= 2 and len(parts[-1]) == 2:
        return parts[-1].upper()
    return "US"


def parse_music_input(value: str) -> Optional[tuple[str, str]]:
    value = value.strip()

    if ISRC_RE.fullmatch(value):
        return "isrc", value.upper()

    spotify_uri = re.fullmatch(r"spotify:track:([A-Za-z0-9]+)", value)
    if spotify_uri:
        return "spotify", spotify_uri.group(1)

    parsed = urlparse(value)
    host = parsed.netloc.lower().split(":", 1)[0]
    parts = [part for part in parsed.path.split("/") if part]

    # Inline search results use a public MusicLink URL whose ``q`` parameter
    # contains the original Apple Music track URL. Unwrap it before resolving.
    if host in {"musiclink.one", "www.musiclink.one", "ml.jadquir.com", "www.ml.jadquir.com"}:
        wrapped_urls = parse_qs(parsed.query).get("q")
        if wrapped_urls:
            wrapped_url = wrapped_urls[0].strip()
            if wrapped_url and wrapped_url != value:
                return parse_music_input(wrapped_url)
        if host in {"musiclink.one", "www.musiclink.one"}:
            return "musiclink", value

    if host in {"open.spotify.com", "play.spotify.com"} and len(parts) >= 2 and parts[0] == "track":
        return "spotify", parts[1]

    if host.endswith("music.apple.com") or host == "itunes.apple.com":
        query = parse_qs(parsed.query)
        track_ids = query.get("i")
        if track_ids and track_ids[0].isdigit():
            return "apple_music", track_ids[0]
        if parts and parts[-1].isdigit() and "song" in parts:
            return "apple_music", parts[-1]

    if host in {"deezer.com", "www.deezer.com", "link.deezer.com"} and "track" in parts:
        index = parts.index("track")
        if len(parts) > index + 1 and parts[index + 1].isdigit():
            return "deezer", parts[index + 1]

    if host in {"tidal.com", "listen.tidal.com"} and "track" in parts:
        index = parts.index("track")
        if len(parts) > index + 1 and parts[index + 1].isdigit():
            return "tidal", parts[index + 1]

    return None


def format_links(result: dict) -> Optional[str]:
    links = result.get("platforms")
    if not isinstance(links, dict):
        return None

    lines = ["I've found it on the following services:"]
    for platform, label in PLATFORM_LABELS.items():
        platform_url = links.get(platform)
        if isinstance(platform_url, str) and platform_url.startswith(("https://", "http://")):
            lines.append(f'<a href="{html.escape(platform_url, quote=True)}">{html.escape(label)}</a>')

    return "\n".join(lines) if len(lines) > 1 else None


async def resolve_links(value: str, client: MusicLinkClient) -> Optional[str]:
    parsed = parse_music_input(value)
    if not parsed:
        return None
    platform, identifier = parsed
    result = await client.resolve(platform, identifier)
    return format_links(result) if result else None


def prefilled_musiclink_url(source_url: str) -> str:
    return f"{MUSICLINK_PUBLIC_BASE}/resolve?q={quote(source_url, safe='')}"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            context.bot_data["settings"].welcome_message(),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=SEARCH_KEYBOARD,
            disable_web_page_preview=True,
        )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.text:
        return

    candidates: list[str] = []
    for entity in message.entities or []:
        if entity.type == "text_link" and entity.url:
            candidates.append(entity.url)
        elif entity.type == "url":
            candidates.append(message.parse_entity(entity))

    text = message.text.strip()
    if ISRC_RE.fullmatch(text) or text.startswith("spotify:track:"):
        candidates.append(text)

    if not candidates:
        return

    for candidate in candidates:
        answer = await resolve_links(candidate, context.bot_data["musiclink"])
        if answer:
            await message.reply_text(
                answer,
                parse_mode=ParseMode.HTML,
                reply_markup=SEARCH_KEYBOARD,
                disable_web_page_preview=True,
            )
            return

    await message.reply_text(
        "I couldn't resolve this track. Send a Spotify, Apple Music, Deezer or TIDAL track link, or a valid ISRC.",
        reply_markup=SEARCH_KEYBOARD,
    )


async def inline_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query_object = update.inline_query
    if not query_object:
        return

    query = query_object.query.strip()
    if not query:
        await query_object.answer([], cache_time=5)
        return

    country = normalize_country(query_object.from_user.language_code)

    payload = await context.bot_data["itunes"].search(query, country)
    if payload is None:
        await query_object.answer([], cache_time=5)
        return

    results = []
    for track in payload.get("results", []):
        track_id = track.get("trackId")
        track_name = track.get("trackName")
        artist_name = track.get("artistName")
        apple_url = track.get("trackViewUrl")

        if not all((track_id, track_name, artist_name, apple_url)):
            continue

        results.append(
            InlineQueryResultArticle(
                id=str(track_id),
                title=f"{track_name} — {artist_name}",
                description=track.get("collectionName"),
                thumbnail_url=track.get("artworkUrl100") or track.get("artworkUrl60"),
                # Inline messages also work in chats where this bot is absent.
                input_message_content=InputTextMessageContent(prefilled_musiclink_url(apple_url)),
                reply_markup=SEARCH_KEYBOARD,
            )
        )

    # Results depend on the requesting user's country/storefront.
    await query_object.answer(results, cache_time=60, is_personal=True)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOGGER.error(
        "Unhandled Telegram error: update_id=%s error_type=%s",
        getattr(update, "update_id", None),
        type(context.error).__name__,
    )


