"""Long-lived API clients, explicit failures and bounded request retries."""

import asyncio
import logging
import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from typing import Optional
from urllib.parse import urlsplit

import httpx

from cache import AsyncTTLCache

LOGGER = logging.getLogger(__name__)
MUSICLINK_API_BASE = "https://api.musiclink.one/v2"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
USER_AGENT = "SongLinkTelegramBot/3.0"


class ErrorKind(Enum):
    INVALID_INPUT = "invalid_input"
    NOT_FOUND = "not_found"
    AUTH = "authentication"
    RATE_LIMIT = "rate_limit"
    QUOTA = "quota_exhausted"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    INVALID_RESPONSE = "invalid_response"


class ServiceError(Exception):
    def __init__(self, kind: ErrorKind, *, retry_after=None):
        super().__init__(kind.value)
        self.kind = kind
        self.retry_after = retry_after


def retry_after_seconds(value):
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


class RateLimiter:
    def __init__(self, per_second=1, per_minute=10, *, clock=time.monotonic, sleep=asyncio.sleep):
        if per_second < 1 or per_minute < 1:
            raise ValueError("Rate limits must be positive")
        self.per_second = per_second
        self.per_minute = per_minute
        self.clock = clock
        self.sleep = sleep
        self.starts = deque()
        self.lock = asyncio.Lock()
        self.blocked_until = 0.0

    def pause_for(self, seconds):
        self.blocked_until = max(self.blocked_until, self.clock() + seconds)

    async def acquire(self, max_wait=None):
        deadline = self.clock() + max_wait if max_wait is not None else math.inf
        async with self.lock:
            while True:
                now = self.clock()
                while self.starts and self.starts[0] <= now - 60:
                    self.starts.popleft()
                delay = max(0.0, self.blocked_until - now)
                for count, window in ((self.per_second, 1), (self.per_minute, 60)):
                    if len(self.starts) >= count:
                        delay = max(delay, self.starts[-count] + window - now)
                if now + delay > deadline:
                    raise ServiceError(ErrorKind.RATE_LIMIT, retry_after=delay)
                if delay <= 0:
                    self.starts.append(now)
                    return
                await self.sleep(delay)


class MusicLinkClient:
    def __init__(self, api_key, *, http=None, limiter=None, attempts=3, sleep=asyncio.sleep, deadline=45.0):
        self.http = http if http is not None else httpx.AsyncClient(timeout=30.0)
        self.limiter = limiter if limiter is not None else RateLimiter()
        self.headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json", "User-Agent": USER_AGENT}
        self.attempts = attempts
        self.sleep = sleep
        self.deadline = deadline

    async def aclose(self):
        await self.http.aclose()

    async def resolve(self, platform: Optional[str], identifier: str) -> dict:
        try:
            return await asyncio.wait_for(self._resolve(platform, identifier), timeout=self.deadline)
        except asyncio.TimeoutError:
            raise ServiceError(ErrorKind.TIMEOUT) from None

    async def _resolve(self, platform, identifier):
        params = {"q": identifier}
        if platform is not None:
            params["platform"] = platform
        for attempt in range(self.attempts):
            await self.limiter.acquire(max_wait=5.0)
            try:
                response = await self.http.get(f"{MUSICLINK_API_BASE}/resolve", params=params, headers=self.headers)
            except httpx.TimeoutException:
                failure = ErrorKind.TIMEOUT
            except httpx.RequestError:
                failure = ErrorKind.UNAVAILABLE
            else:
                status = response.status_code
                if status in {401, 403}:
                    raise ServiceError(ErrorKind.AUTH)
                if status == 404:
                    raise ServiceError(ErrorKind.NOT_FOUND)
                if status in {400, 422}:
                    raise ServiceError(ErrorKind.INVALID_INPUT)
                if status == 429:
                    delay = retry_after_seconds(response.headers.get("Retry-After"))
                    if delay is None:
                        raise ServiceError(ErrorKind.QUOTA)
                    self.limiter.pause_for(delay)
                    if delay > 5 or attempt == self.attempts - 1:
                        raise ServiceError(ErrorKind.RATE_LIMIT, retry_after=delay)
                    continue
                if status >= 500:
                    failure = ErrorKind.UNAVAILABLE
                elif not response.is_success:
                    raise ServiceError(ErrorKind.UNAVAILABLE)
                else:
                    return self._item(response)
            if attempt == self.attempts - 1:
                raise ServiceError(failure)
            await self.sleep(0.5 * (2 ** attempt))
        raise ServiceError(ErrorKind.UNAVAILABLE)

    @staticmethod
    def _item(response):
        try:
            payload = response.json()
        except ValueError:
            raise ServiceError(ErrorKind.INVALID_RESPONSE) from None
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise ServiceError(ErrorKind.INVALID_RESPONSE)
        data = payload.get("data")
        if not isinstance(data, list):
            raise ServiceError(ErrorKind.INVALID_RESPONSE)
        if not data:
            raise ServiceError(ErrorKind.NOT_FOUND)
        item = data[0]
        if not isinstance(item, dict) or not isinstance(item.get("platforms"), dict):
            raise ServiceError(ErrorKind.INVALID_RESPONSE)
        return item


def http_url(value):
    if not isinstance(value, str) or any(character.isspace() or ord(character) < 32 for character in value):
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme in {"http", "https"} and parsed.hostname
                and not parsed.username and not parsed.password and parsed.port in {None, 80, 443}):
            return value
    except ValueError:
        pass
    return None


@dataclass(frozen=True)
class SearchTrack:
    id: str
    title: str
    artist: str
    url: str
    collection: Optional[str] = None
    artwork: Optional[str] = None


class ItunesClient:
    def __init__(self, *, http=None, sleep=asyncio.sleep):
        self.http = http if http is not None else httpx.AsyncClient(timeout=15.0)
        self.sleep = sleep
        self.cache = AsyncTTLCache(ttl=60, max_size=128)

    async def aclose(self):
        await self.cache.aclose()
        await self.http.aclose()

    async def search(self, query, country):
        return await self.cache.get_or_create((query.strip().casefold(), country), lambda: self._search(query, country))

    async def _search(self, query, country):
        try:
            return await asyncio.wait_for(self._request(query, country), timeout=15.0)
        except asyncio.TimeoutError:
            raise ServiceError(ErrorKind.TIMEOUT) from None

    async def _request(self, query, country):
        for attempt in range(2):
            try:
                response = await self.http.get(
                    ITUNES_SEARCH_URL,
                    params={"term": query, "country": country, "media": "music", "entity": "song", "limit": 10},
                    headers={"User-Agent": USER_AGENT},
                )
            except httpx.TimeoutException:
                failure = ErrorKind.TIMEOUT
            except httpx.RequestError:
                failure = ErrorKind.UNAVAILABLE
            else:
                if response.status_code < 500:
                    if not response.is_success:
                        raise ServiceError(ErrorKind.UNAVAILABLE)
                    return self._tracks(response)
                failure = ErrorKind.UNAVAILABLE
            if attempt == 1:
                raise ServiceError(failure)
            await self.sleep(0.5)

    @staticmethod
    def _tracks(response):
        try:
            payload = response.json()
        except ValueError:
            raise ServiceError(ErrorKind.INVALID_RESPONSE) from None
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ServiceError(ErrorKind.INVALID_RESPONSE)
        tracks = []
        for track in payload["results"][:10]:
            if not isinstance(track, dict):
                continue
            identifier = track.get("trackId")
            title, artist = track.get("trackName"), track.get("artistName")
            url = http_url(track.get("trackViewUrl"))
            if (isinstance(identifier, bool) or not isinstance(identifier, (int, str))
                    or len(str(identifier)) > 64 or not str(identifier).isascii()
                    or not str(identifier).isdigit() or int(identifier) <= 0
                    or not isinstance(title, str) or not title.strip()
                    or not isinstance(artist, str) or not artist.strip() or not url):
                continue
            collection = track.get("collectionName")
            tracks.append(SearchTrack(
                str(identifier), title, artist, url,
                collection if isinstance(collection, str) else None,
                http_url(track.get("artworkUrl100")) or http_url(track.get("artworkUrl60")),
            ))
        return tracks
