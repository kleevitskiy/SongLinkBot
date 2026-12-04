import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import quote

import httpx

import handlers as bot
from clients import ErrorKind, ItunesClient, MusicLinkClient, RateLimiter, ServiceError
from resolver import MusicInput, Resolver


TRACK = {
    "type": "track",
    "id": "h8aN_1K9",
    "platforms": {
        "musiclink": "https://musiclink.one/song/rick-astley/never-gonna-give-you-up?i=2",
        "spotify": "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
        "apple_music": "https://music.apple.com/song/1559885421",
        "amazon_store": "https://amazon.com/dp/B0DZTSF3YS",
        "jiosaavn": "https://www.jiosaavn.com/song/example",
        "bandcamp": "https://example.bandcamp.com/track/example",
    },
}
ASYNC_CLIENT = httpx.AsyncClient


class MusicLinkTests(unittest.IsolatedAsyncioTestCase):
    @contextmanager
    def mock_api(self, handler):
        http = ASYNC_CLIENT(transport=httpx.MockTransport(handler), timeout=30.0)
        self.addAsyncCleanup(http.aclose)
        musiclink = MusicLinkClient("test-key", http=http, limiter=RateLimiter(1000, 10000), attempts=1)
        resolver = Resolver(musiclink)
        self.addAsyncCleanup(resolver.aclose)
        itunes = ItunesClient(http=http)
        self.addAsyncCleanup(itunes.aclose)
        context = SimpleNamespace(bot_data={"musiclink": musiclink, "resolver": resolver, "itunes": itunes})
        yield context

    async def test_supported_inputs_use_v2_resolve_and_platforms(self):
        urls = [
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT?si=example",
            "https://music.apple.com/us/album/example/123?i=1559885421",
            "https://music.apple.com/song/1559885421",
            "https://www.deezer.com/us/track/14408104",
            "https://listen.tidal.com/track/491206012",
            TRACK["platforms"]["musiclink"],
        ]
        cases = [(url, url) for url in urls] + [
            ("spotify:track:4cOdK2wGLETKBW3PvgPWqT", "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"),
            ("gbarl0600786", "GBARL0600786"),
        ]
        for value, identifier in cases:
            with self.subTest(value=value):
                requests = []

                def handler(request):
                    requests.append(request)
                    self.assertEqual(str(request.url.copy_with(query=None)), "https://api.musiclink.one/v2/resolve")
                    self.assertEqual(dict(request.url.params), {"q": identifier})
                    self.assertEqual(request.headers["Authorization"], "Bearer test-key")
                    self.assertEqual(request.extensions["timeout"]["read"], 30.0)
                    return httpx.Response(200, json={"success": True, "data": [TRACK]})

                with self.mock_api(handler) as context:
                    answer = await bot.resolve_links(value, context.bot_data["resolver"])
                self.assertEqual(len(requests), 1)
                for label in ("MusicLink", "Spotify", "Apple Music", "Amazon Store", "JioSaavn", "Bandcamp"):
                    self.assertIn(f">{label}</a>", answer)

    async def test_old_and_new_wrapped_links(self):
        source = "https://music.apple.com/us/album/example/123?i=1559885421&uo=4"
        for base in ("https://ml.jadquir.com/", "https://musiclink.one/", "https://musiclink.one/resolve"):
            with self.subTest(base=base):
                wrapped = f"{base}?q={quote(source, safe='')}"
                self.assertEqual(bot.parse_music_input(wrapped), MusicInput(source))
        generated = bot.prefilled_musiclink_url(source)
        self.assertTrue(generated.startswith("https://musiclink.one/resolve?q="))
        self.assertEqual(bot.parse_music_input(generated), MusicInput(source))

    async def test_http_errors_do_not_retry_aliases(self):
        for status in (400, 401, 404, 405, 429, 500):
            with self.subTest(status=status):
                requests = []

                def handler(request):
                    requests.append(request)
                    return httpx.Response(status, json={"success": False, "error": "Example error"})

                with self.mock_api(handler) as context, self.assertRaises(ServiceError) as caught:
                    await bot.resolve_links("https://music.apple.com/song/1559885421", context.bot_data["resolver"])
                self.assertEqual(len(requests), 1)
                expected = {400: ErrorKind.INVALID_INPUT, 401: ErrorKind.AUTH, 404: ErrorKind.NOT_FOUND,
                            405: ErrorKind.UNAVAILABLE, 429: ErrorKind.QUOTA, 500: ErrorKind.UNAVAILABLE}
                self.assertEqual(caught.exception.kind, expected[status])

    async def test_invalid_responses(self):
        payloads = [None, [], {}, {"success": False, "error": "No match"}]
        payloads += [{"success": True, "data": data} for data in (None, {}, [], [None], ["invalid"], [{}])]
        for payload in payloads:
            with self.subTest(payload=payload):
                def handler(request):
                    return httpx.Response(200, content=b"null") if payload is None else httpx.Response(200, json=payload)

                with self.mock_api(handler) as context, self.assertRaises(ServiceError):
                    await bot.resolve_links("GBARL0600786", context.bot_data["resolver"])
        with self.mock_api(lambda request: httpx.Response(200, text="<html>Bad gateway</html>")) as context, self.assertRaises(ServiceError):
            await bot.resolve_links("GBARL0600786", context.bot_data["resolver"])

    async def test_timeout_returns_no_result(self):
        def handler(request):
            raise httpx.ReadTimeout("Timed out", request=request)

        with self.mock_api(handler) as context, self.assertRaises(ServiceError) as caught:
            await bot.resolve_links("GBARL0600786", context.bot_data["resolver"])

    async def test_multiple_matches_use_first_item(self):
        response = {"success": True, "data": [TRACK, {"platforms": {"spotify": "https://example.com/other"}}]}
        with self.mock_api(lambda request: httpx.Response(200, json=response)) as context:
            answer = await bot.resolve_links("GBARL0600786", context.bot_data["resolver"])
        self.assertIn(TRACK["platforms"]["spotify"], answer)
        self.assertNotIn("https://example.com/other", answer)

    async def test_inline_result_contains_universal_link_without_second_update(self):
        apple_url = "https://music.apple.com/us/album/example/123?i=1559885421"
        track = {"trackId": 1559885421, "trackName": "Example", "artistName": "Artist", "trackViewUrl": apple_url}
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.host == "itunes.apple.com":
                return httpx.Response(200, json={"results": [track]})
            self.fail("Inline search must not resolve every search result through the paid API")

        inline = SimpleNamespace(query="Example", from_user=SimpleNamespace(language_code="en-US"), answer=AsyncMock())
        with self.mock_api(handler) as context:
            await bot.inline_query(SimpleNamespace(inline_query=inline), context)
            article = inline.answer.call_args.args[0][0]
            selected_url = article.input_message_content.message_text
        self.assertEqual(len(requests), 1)
        self.assertEqual(selected_url, "https://musiclink.one/resolve?q=" + quote(apple_url, safe=""))
        self.assertTrue(inline.answer.call_args.kwargs["is_personal"])

    def test_format_links_escapes_urls_and_ignores_invalid_values(self):
        answer = bot.format_links({"platforms": {"spotify": 'https://example.com/?a=1&b="2"', "tidal": None, "deezer": "javascript:alert(1)"}})
        self.assertIn('href="https://example.com/?a=1&amp;b=&quot;2&quot;"', answer)
        self.assertNotIn("TIDAL", answer)
        self.assertNotIn("javascript:", answer)
        self.assertIsNone(bot.format_links({"platforms": {}}))


if __name__ == "__main__":
    unittest.main()
