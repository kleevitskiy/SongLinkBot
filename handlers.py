"""Telegram presentation and handlers; dependencies are supplied by the application."""

import html
import logging
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultArticle, InputTextMessageContent, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from clients import MusicLinkClient
from resolver import ISRC_RE, UPC_RE, parse_music_input, prefilled_musiclink_url

LOGGER = logging.getLogger(__name__)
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
    result = await client.resolve(parsed.platform, parsed.query)
    return format_links(result) if result else None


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
    if ISRC_RE.fullmatch(text) or UPC_RE.fullmatch(text) or text.startswith("spotify:"):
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


