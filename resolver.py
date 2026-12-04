"""Normalize supported music inputs without duplicating MusicLink's URL parser."""

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit, urlunsplit

from cache import AsyncTTLCache
from clients import ErrorKind, ServiceError

MUSICLINK_PUBLIC_BASE = "https://musiclink.one"
ISRC_RE = re.compile(r"^[A-Z]{2}-?[A-Z0-9]{3}-?\d{2}-?\d{5}$", re.IGNORECASE | re.ASCII)
UPC_RE = re.compile(r"^\d{12,14}$", re.ASCII)
MAX_INPUT_LENGTH = 2048
STREAMING_DOMAINS = {
    "spotify.com", "spotify.link", "music.apple.com", "itunes.apple.com", "apple.co",
    "youtube.com", "youtu.be", "soundcloud.com", "deezer.com", "tidal.com",
    "musiclink.one", "music.amazon.com", "music.amazon.co.uk", "music.amazon.de",
    "music.amazon.co.jp", "pandora.com", "qobuz.com", "music.yandex.ru",
    "music.yandex.com", "music.yandex.kz", "music.yandex.by", "boomplay.com",
    "anghami.com", "audiomack.com", "shazam.com", "jiosaavn.com", "bandcamp.com",
}
LEGACY_DOMAINS = {"ml.jadquir.com", "www.ml.jadquir.com"}


@dataclass(frozen=True)
class MusicInput:
    query: str
    platform: Optional[str] = None


def parse_music_input(value: str) -> Optional[MusicInput]:
    for _ in range(5):
        value = value.strip()
        if not value or len(value) > MAX_INPUT_LENGTH:
            return None
        if ISRC_RE.fullmatch(value):
            return MusicInput(value.replace("-", "").upper())
        if UPC_RE.fullmatch(value):
            return MusicInput(value)
        uri = re.fullmatch(r"spotify:(track|album|artist):([A-Za-z0-9]+)", value)
        if uri:
            return MusicInput(f"https://open.spotify.com/{uri[1]}/{uri[2]}")
        if any(character.isspace() or ord(character) < 32 for character in value):
            return None
        try:
            parsed = urlsplit(value if "://" in value else "https://" + value)
            host = (parsed.hostname or "").lower()
            if (parsed.scheme not in {"https", "http"} or parsed.username or parsed.password
                    or parsed.port not in {None, 80, 443}):
                return None
        except ValueError:
            return None
        if host in LEGACY_DOMAINS or host in {"musiclink.one", "www.musiclink.one"}:
            wrapped = parse_qs(parsed.query).get("q")
            if wrapped:
                value = wrapped[0]
                continue
            if host in LEGACY_DOMAINS:
                return None
        if not any(host == domain or host.endswith("." + domain) for domain in STREAMING_DOMAINS):
            return None
        # Keep the original path and query so the API can distinguish albums,
        # artists, track query parameters and service-specific share links.
        return MusicInput(urlunsplit((parsed.scheme, host, parsed.path, parsed.query, "")))
    return None


def prefilled_musiclink_url(source_url: str) -> str:
    return f"{MUSICLINK_PUBLIC_BASE}/resolve?q={quote(source_url, safe='')}"


class Resolver:
    def __init__(self, client, *, ttl=300, max_size=512, clock=None):
        self.client = client
        kwargs = {} if clock is None else {"clock": clock}
        self.cache = AsyncTTLCache(ttl=ttl, max_size=max_size, **kwargs)

    async def resolve(self, value):
        parsed = parse_music_input(value)
        if parsed is None:
            raise ServiceError(ErrorKind.INVALID_INPUT)
        key = parsed
        if parsed.query.startswith(("https://", "http://")):
            url = urlsplit(parsed.query)
            tracking = {"si"} if url.hostname in {"open.spotify.com", "play.spotify.com"} else set()
            if url.hostname in {"music.apple.com", "itunes.apple.com"}:
                tracking.add("uo")
            query = urlencode(sorted((name, value) for name, value in parse_qsl(url.query, keep_blank_values=True)
                                     if name not in tracking and not name.startswith("utm_")))
            key = MusicInput(urlunsplit((url.scheme, url.netloc, url.path, query, "")), parsed.platform)
        return await self.cache.get_or_create(key, lambda: self.client.resolve(parsed.platform, parsed.query))

    async def aclose(self):
        await self.cache.aclose()
