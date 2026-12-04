#!/usr/bin/env python3
"""Application entry point. Importing it does not load credentials or start I/O."""

import asyncio
import logging

from telegram.ext import Application, CommandHandler, InlineQueryHandler, MessageHandler, filters

from clients import ItunesClient, MusicLinkClient, RateLimiter
from config import Settings
from handlers import error_handler, handle_message, inline_query, start
from log_setup import configure_logging
from resolver import Resolver
from scheduling import UpdateQueue

LOGGER = logging.getLogger(__name__)


async def start_services(application: Application) -> None:
    settings = application.bot_data["settings"]
    application.bot_data["musiclink"] = MusicLinkClient(
        settings.musiclink_api_key,
        limiter=RateLimiter(settings.musiclink_per_second, settings.musiclink_per_minute),
    )
    application.bot_data["resolver"] = Resolver(
        application.bot_data["musiclink"], ttl=settings.resolve_cache_ttl, max_size=settings.resolve_cache_size,
    )
    application.bot_data["itunes"] = ItunesClient()


async def close_services(application: Application) -> None:
    if "resolver" in application.bot_data:
        await application.bot_data["resolver"].aclose()
    await asyncio.gather(*(application.bot_data[name].aclose()
                           for name in ("musiclink", "itunes") if name in application.bot_data))


def build_application(settings: Settings) -> Application:
    queue = UpdateQueue()
    application = (Application.builder().token(settings.bot_token)
                   .concurrent_updates(settings.concurrent_updates).update_queue(queue)
                   .post_init(start_services).post_shutdown(close_services).build())
    application.bot_data["settings"] = settings
    application.bot_data["update_queue"] = queue
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    application.add_handler(InlineQueryHandler(inline_query))
    application.add_error_handler(error_handler)
    return application


def main() -> None:
    settings = Settings.load()
    configure_logging((settings.bot_token, settings.musiclink_api_key))
    application = build_application(settings)
    LOGGER.info("Listening...")
    application.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
