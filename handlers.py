"""Telegram presentation and handlers; dependencies are supplied by the application."""

import asyncio
import html
import logging
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultArticle, InputTextMessageContent, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from clients import ErrorKind, ServiceError
from resolver import ISRC_RE, UPC_RE, Resolver, parse_music_input, prefilled_musiclink_url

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


async def resolve_links(value: str, resolver: Resolver) -> str:
    answer = format_links(await resolver.resolve(value))
    if answer is None:
        raise ServiceError(ErrorKind.NOT_FOUND)
    return answer


ERROR_MESSAGES = {
    ErrorKind.AUTH: "MusicLink authentication failed. The bot owner needs to check the API key.",
    ErrorKind.RATE_LIMIT: "MusicLink is busy. Please try again in a little while.",
    ErrorKind.QUOTA: "The bot's monthly MusicLink allowance has been exhausted. Please try again next month.",
    ErrorKind.TIMEOUT: "MusicLink took too long to respond. Please try again shortly.",
    ErrorKind.UNAVAILABLE: "MusicLink is temporarily unavailable. Please try again shortly.",
    ErrorKind.INVALID_RESPONSE: "MusicLink returned an invalid response. Please try again shortly.",
}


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

    for candidate in dict.fromkeys(candidates):
        try:
            answer = await resolve_links(candidate, context.bot_data["resolver"])
        except ServiceError as error:
            if error.kind in {ErrorKind.INVALID_INPUT, ErrorKind.NOT_FOUND}:
                continue
            LOGGER.warning("MusicLink lookup failed: kind=%s", error.kind.value)
            await message.reply_text(ERROR_MESSAGES[error.kind], reply_markup=SEARCH_KEYBOARD)
            return
        await message.reply_text(
            answer, parse_mode=ParseMode.HTML, reply_markup=SEARCH_KEYBOARD,
            disable_web_page_preview=True,
        )
        return

    await message.reply_text(
        "I couldn't find this music. Send a supported song, album or artist link, an ISRC or an album UPC.",
        reply_markup=SEARCH_KEYBOARD,
    )


def inline_budget(query, context):
    queue = context.bot_data.get("update_queue")
    return min(4.0, queue.remaining(query)) if queue is not None else 4.0


async def answer_inline(query, context, results, **kwargs):
    if inline_budget(query, context) <= 0:
        return
    try:
        await query.answer(results, **kwargs)
    except BadRequest as error:
        # Telegram may already have expired a query fetched after downtime.
        description = str(error).lower()
        if "query is too old" not in description and "query id is invalid" not in description and "query_id_invalid" not in description:
            raise


async def inline_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query_object = update.inline_query
    if not query_object:
        return

    budget = inline_budget(query_object, context)
    if budget <= 0:
        return
    query = query_object.query.strip()
    if not query:
        await answer_inline(query_object, context, [], cache_time=5)
        return

    country = normalize_country(query_object.from_user.language_code)

    try:
        tracks = await asyncio.wait_for(context.bot_data["itunes"].search(query, country), timeout=budget)
    except (ServiceError, asyncio.TimeoutError) as error:
        kind = error.kind.value if isinstance(error, ServiceError) else "timeout"
        LOGGER.warning("iTunes search failed: kind=%s", kind)
        await answer_inline(query_object, context, [], cache_time=5)
        return

    results = []
    for track in tracks:
        results.append(
            InlineQueryResultArticle(
                id=track.id,
                title=f"{track.title} — {track.artist}",
                description=track.collection,
                thumbnail_url=track.artwork,
                # Inline messages also work in chats where this bot is absent.
                input_message_content=InputTextMessageContent(prefilled_musiclink_url(track.url)),
                reply_markup=SEARCH_KEYBOARD,
            )
        )

    # Results depend on the requesting user's country/storefront.
    await answer_inline(query_object, context, results, cache_time=60, is_personal=True)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOGGER.error(
        "Unhandled Telegram error: update_id=%s error_type=%s",
        getattr(update, "update_id", None),
        type(context.error).__name__,
    )


