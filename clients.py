"""Long-lived HTTP clients and an account-wide MusicLink request limiter."""

import asyncio
import logging
import time
from collections import deque
from typing import Optional

import httpx

LOGGER = logging.getLogger(__name__)
MUSICLINK_API_BASE = "https://api.musiclink.one/v2"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
API_PLATFORMS = {"spotify", "apple_music", "deezer", "tidal", "isrc", "musiclink"}
USER_AGENT = "SongLinkTelegramBot/3.0"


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

    async def acquire(self):
        async with self.lock:
            while True:
                now = self.clock()
                while self.starts and self.starts[0] <= now - 60:
                    self.starts.popleft()
                delay = 0.0
                for count, window in ((self.per_second, 1), (self.per_minute, 60)):
                    if len(self.starts) >= count:
                        delay = max(delay, self.starts[-count] + window - now)
                if delay <= 0:
                    self.starts.append(now)
                    return
                await self.sleep(delay)


class MusicLinkClient:
    def __init__(self, api_key, *, http=None, limiter=None):
        self.http = http if http is not None else httpx.AsyncClient(timeout=30.0)
        self.limiter = limiter if limiter is not None else RateLimiter()
        self.headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json", "User-Agent": USER_AGENT}

    async def aclose(self):
        await self.http.aclose()

    async def resolve(self, platform: str, identifier: str) -> Optional[dict]:
        if platform is not None and platform not in API_PLATFORMS:
            return None
        await self.limiter.acquire()
        params = {"q": identifier}
        if platform is not None:
            params["platform"] = platform
        try:
            response = await self.http.get(f"{MUSICLINK_API_BASE}/resolve", params=params, headers=self.headers)
        except httpx.HTTPError:
            LOGGER.warning("MusicLink request failed")
            return None
        if response.status_code == 401:
            LOGGER.error("MusicLink rejected the API key")
            return None
        if response.status_code == 429:
            LOGGER.warning("MusicLink API rate limit reached")
            return None
        try:
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            LOGGER.warning("Invalid MusicLink response: HTTP %s", response.status_code)
            return None
        results = payload.get("data") if isinstance(payload, dict) else None
        if (isinstance(payload, dict) and payload.get("success") is True
                and isinstance(results, list) and results and isinstance(results[0], dict)):
            return results[0]
        LOGGER.warning("MusicLink resolve returned no result")
        return None


class ItunesClient:
    def __init__(self, *, http=None):
        self.http = http if http is not None else httpx.AsyncClient(timeout=15.0)

    async def aclose(self):
        await self.http.aclose()

    async def search(self, query, country):
        try:
            response = await self.http.get(
                ITUNES_SEARCH_URL,
                params={"term": query, "country": country, "media": "music", "entity": "song", "limit": 10},
                headers={"User-Agent": USER_AGENT},
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            LOGGER.warning("iTunes Search request failed")
            return None
