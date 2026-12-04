"""Validated runtime settings, loaded explicitly at startup."""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(repr=False)
    musiclink_api_key: str = field(repr=False)
    concurrent_updates: int = 8
    musiclink_per_second: int = 1
    musiclink_per_minute: int = 10
    resolve_cache_ttl: int = 300
    resolve_cache_size: int = 512
    welcome_message_file: str = str(Path(__file__).with_name("WelcomeMessageShort.md"))

    @classmethod
    def load(cls, argv=None, environ=None):
        argv = sys.argv if argv is None else argv
        environ = os.environ if environ is None else environ

        def credential(name, index):
            value = environ.get(name, "").strip()
            if not value and len(argv) > index:
                value = argv[index].strip()
            if not value:
                raise SystemExit(f"Missing {name}. Set the environment variable or command-line argument {index}.")
            return value

        def positive_int(name, default, maximum):
            try:
                value = int(environ.get(name, str(default)))
                if 1 <= value <= maximum:
                    return value
            except ValueError:
                pass
            raise SystemExit(f"{name} must be an integer between 1 and {maximum}.")

        return cls(
            bot_token=credential("TELEGRAM_BOT_TOKEN", 1),
            musiclink_api_key=credential("MUSICLINK_API_KEY", 2),
            concurrent_updates=positive_int("CONCURRENT_UPDATES", 8, 64),
            musiclink_per_second=positive_int("MUSICLINK_PER_SECOND", 1, 100),
            musiclink_per_minute=positive_int("MUSICLINK_PER_MINUTE", 10, 10000),
            resolve_cache_ttl=positive_int("RESOLVE_CACHE_TTL_SECONDS", 300, 86400),
            resolve_cache_size=positive_int("RESOLVE_CACHE_SIZE", 512, 10000),
            welcome_message_file=environ.get("WELCOME_MESSAGE_FILE", cls.welcome_message_file),
        )

    def welcome_message(self):
        try:
            return Path(self.welcome_message_file).read_text(encoding="utf-8")
        except OSError:
            return "Send me a Spotify, Apple Music, Deezer or TIDAL track link, or use the Search button."
