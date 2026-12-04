import asyncio
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from SongLinkBot import build_application, close_services, start_services
from clients import ItunesClient, MusicLinkClient, RateLimiter
from config import Settings
from handlers import handle_message, inline_query
from resolver import Resolver


class SettingsTests(unittest.TestCase):
    def test_import_needs_no_tokens(self):
        result = subprocess.run([sys.executable, '-c', 'import SongLinkBot'],
                                env={'PATH': '/usr/bin', 'PYTHONDONTWRITEBYTECODE': '1'},
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_credentials_and_settings_are_validated(self):
        settings = Settings.load(['bot', 'token', 'key'], {})
        self.assertEqual(settings.bot_token, 'token')
        self.assertNotIn('token', repr(settings))
        self.assertNotIn("'key'", repr(settings))
        with self.assertRaises(SystemExit):
            Settings.load(['bot'], {})
        for value in ('0', '-1', 'invalid', '65'):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                Settings.load(['bot', 'token', 'key'], {'CONCURRENT_UPDATES': value})


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_clients_are_reused_and_closed_at_shutdown(self):
        application = build_application(Settings('123:token', 'key'))
        self.assertEqual(application.concurrent_updates, 8)
        await start_services(application)
        http = application.bot_data['musiclink'].http
        self.assertFalse(http.is_closed)
        self.assertIs(application.bot_data['musiclink'].http, http)
        await close_services(application)
        self.assertTrue(http.is_closed)
        self.assertTrue(application.bot_data['itunes'].http.is_closed)

    async def test_rate_limiter_enforces_both_rolling_windows(self):
        now = [0.0]

        async def advance(delay):
            now[0] += delay

        limiter = RateLimiter(2, 3, clock=lambda: now[0], sleep=advance)
        starts = []
        for _ in range(5):
            await limiter.acquire()
            starts.append(now[0])
        self.assertEqual(starts, [0, 0, 1, 60, 60])

    async def test_slow_resolve_does_not_hold_up_another_users_inline_search(self):
        pending = asyncio.Event()
        release = asyncio.Event()

        async def resolve(request):
            pending.set()
            await release.wait()
            return httpx.Response(200, json={'success': True, 'data': [{'platforms': {'spotify': 'https://open.spotify.com/track/test'}}]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(resolve)) as resolve_http:
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'results': []}))) as search_http:
                context = SimpleNamespace(bot_data={
                    'musiclink': MusicLinkClient('key', http=resolve_http),
                    'itunes': ItunesClient(http=search_http),
                })
                context.bot_data['resolver'] = Resolver(context.bot_data['musiclink'])
                self.addAsyncCleanup(context.bot_data['resolver'].aclose)
                application = build_application(Settings('123:token', 'key'))
                processor = application.update_processor
                message = SimpleNamespace(text='GBARL0600786', entities=[], reply_text=AsyncMock())
                inline = SimpleNamespace(query='test', from_user=SimpleNamespace(language_code='en-US'), answer=AsyncMock())
                slow = asyncio.create_task(processor.process_update(None, handle_message(SimpleNamespace(effective_message=message), context)))
                try:
                    await asyncio.wait_for(pending.wait(), 1)
                    await asyncio.wait_for(processor.process_update(None, inline_query(SimpleNamespace(inline_query=inline), context)), 1)
                    inline.answer.assert_awaited_once()
                    self.assertFalse(slow.done())
                finally:
                    release.set()
                    await slow
