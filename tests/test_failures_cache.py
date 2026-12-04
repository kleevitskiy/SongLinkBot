import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from cache import AsyncTTLCache
from clients import ErrorKind, ItunesClient, MusicLinkClient, RateLimiter, ServiceError, retry_after_seconds
from handlers import ERROR_MESSAGES, handle_message, inline_query
from resolver import Resolver


ITEM = {'platforms': {'spotify': 'https://open.spotify.com/track/test'}}


class ApiFailureTests(unittest.IsolatedAsyncioTestCase):
    def client(self, handler, **kwargs):
        now = [0.0]

        async def advance(seconds):
            now[0] += seconds

        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(http.aclose)
        limiter = RateLimiter(100, 1000, clock=lambda: now[0], sleep=advance)
        return MusicLinkClient('key', http=http, limiter=limiter, sleep=advance, **kwargs), now

    async def test_transient_failures_are_retried_and_success_returned(self):
        statuses = iter([500, 503, 200])
        calls = []

        def handler(request):
            status = next(statuses)
            calls.append(status)
            return httpx.Response(status, json={'success': True, 'data': [ITEM]})

        client, now = self.client(handler)
        self.assertEqual(await client.resolve(None, 'GBARL0600786'), ITEM)
        self.assertEqual(calls, [500, 503, 200])
        self.assertEqual(now[0], 1.5)

    async def test_retries_stop_after_three_attempts(self):
        calls = []

        def handler(request):
            calls.append(request)
            raise httpx.ReadTimeout('timeout', request=request)

        client, _ = self.client(handler)
        with self.assertRaises(ServiceError) as caught:
            await client.resolve(None, 'GBARL0600786')
        self.assertEqual(caught.exception.kind, ErrorKind.TIMEOUT)
        self.assertEqual(len(calls), 3)

    async def test_permanent_errors_are_never_retried(self):
        for status, kind in ((400, ErrorKind.INVALID_INPUT), (401, ErrorKind.AUTH),
                             (404, ErrorKind.NOT_FOUND), (429, ErrorKind.QUOTA)):
            calls = []

            def handler(request):
                calls.append(request)
                return httpx.Response(status)

            client, _ = self.client(handler)
            with self.subTest(status=status), self.assertRaises(ServiceError) as caught:
                await client.resolve(None, 'GBARL0600786')
            self.assertEqual(caught.exception.kind, kind)
            self.assertEqual(len(calls), 1)

    async def test_short_retry_after_is_obeyed(self):
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(429, headers={'Retry-After': '1'})
            return httpx.Response(200, json={'success': True, 'data': [ITEM]})

        client, now = self.client(handler)
        self.assertEqual(await client.resolve(None, 'GBARL0600786'), ITEM)
        self.assertEqual(now[0], 1)
        self.assertEqual(len(calls), 2)

    async def test_long_retry_after_pauses_other_requests_without_sleeping(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(429, headers={'Retry-After': '60'})

        client, _ = self.client(handler)
        for _ in range(2):
            with self.assertRaises(ServiceError) as caught:
                await client.resolve(None, 'GBARL0600786')
            self.assertEqual(caught.exception.kind, ErrorKind.RATE_LIMIT)
        self.assertEqual(len(calls), 1)

    async def test_total_deadline_cancels_stalled_request(self):
        async def handler(request):
            await asyncio.Event().wait()

        client, _ = self.client(handler, deadline=0.01)
        with self.assertRaises(ServiceError) as caught:
            await client.resolve(None, 'GBARL0600786')
        self.assertEqual(caught.exception.kind, ErrorKind.TIMEOUT)

    def test_retry_after_rejects_nonfinite_values(self):
        for value in (None, 'invalid', 'nan', 'inf'):
            self.assertIsNone(retry_after_seconds(value))
        self.assertEqual(retry_after_seconds('0'), 0)
        self.assertEqual(retry_after_seconds('Thu, 01 Jan 1970 00:00:00 GMT'), 0)


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_cache_expires_and_evicts_least_recently_used_entry(self):
        now = [0.0]
        cache = AsyncTTLCache(ttl=10, max_size=2, clock=lambda: now[0])
        self.addAsyncCleanup(cache.aclose)
        fetch = AsyncMock(side_effect=['a', 'b', 'c', 'd', 'e'])
        self.assertEqual(await cache.get_or_create('a', fetch), 'a')
        self.assertEqual(await cache.get_or_create('b', fetch), 'b')
        self.assertEqual(await cache.get_or_create('a', fetch), 'a')
        self.assertEqual(await cache.get_or_create('c', fetch), 'c')
        self.assertEqual(await cache.get_or_create('b', fetch), 'd')
        now[0] = 11
        self.assertEqual(await cache.get_or_create('b', fetch), 'e')
        self.assertEqual(fetch.await_count, 5)
        self.assertLessEqual(len(cache.entries), 2)

    async def test_simultaneous_lookups_share_request_even_if_one_waiter_cancels(self):
        started, release = asyncio.Event(), asyncio.Event()
        client = SimpleNamespace(resolve=AsyncMock())

        async def fetch(platform, query):
            started.set()
            await release.wait()
            return ITEM

        client.resolve.side_effect = fetch
        resolver = Resolver(client)
        self.addAsyncCleanup(resolver.aclose)
        first = asyncio.create_task(resolver.resolve('GB-ARL-06-00786'))
        await started.wait()
        second = asyncio.create_task(resolver.resolve('gbarl0600786'))
        await asyncio.sleep(0)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        release.set()
        self.assertEqual(await second, ITEM)
        client.resolve.assert_awaited_once_with(None, 'GBARL0600786')

    async def test_failed_lookups_are_not_cached(self):
        client = SimpleNamespace(resolve=AsyncMock(side_effect=[ServiceError(ErrorKind.UNAVAILABLE), ITEM]))
        resolver = Resolver(client)
        self.addAsyncCleanup(resolver.aclose)
        with self.assertRaises(ServiceError):
            await resolver.resolve('GBARL0600786')
        self.assertEqual(await resolver.resolve('GBARL0600786'), ITEM)
        self.assertEqual(client.resolve.await_count, 2)

    async def test_tracking_parameters_share_cache_but_track_ids_stay_distinct(self):
        client = SimpleNamespace(resolve=AsyncMock(return_value=ITEM))
        resolver = Resolver(client)
        self.addAsyncCleanup(resolver.aclose)
        for query in ('?si=one', '?si=two', '?utm_source=test'):
            await resolver.resolve('https://open.spotify.com/track/example' + query)
        self.assertEqual(client.resolve.await_count, 1)
        await resolver.resolve('https://music.apple.com/us/album/example/123?i=456')
        await resolver.resolve('https://music.apple.com/us/album/example/123?i=789')
        self.assertEqual(client.resolve.await_count, 3)


class HandlerFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_users_see_different_service_failures(self):
        for kind, expected in ERROR_MESSAGES.items():
            with self.subTest(kind=kind):
                resolver = SimpleNamespace(resolve=AsyncMock(side_effect=ServiceError(kind)))
                message = SimpleNamespace(text='GBARL0600786', entities=[], reply_text=AsyncMock())
                await handle_message(SimpleNamespace(effective_message=message), SimpleNamespace(bot_data={'resolver': resolver}))
                self.assertEqual(message.reply_text.call_args.args[0], expected)

    async def test_bad_itunes_payloads_are_answered_with_empty_results(self):
        for payload in (None, [], {}, {'results': None}, {'results': {}}, {'results': [None, 'bad', {'trackId': []}]}):
            with self.subTest(payload=payload):
                async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'null') if payload is None else httpx.Response(200, json=payload))) as http:
                    client = ItunesClient(http=http)
                    self.addAsyncCleanup(client.aclose)
                    inline = SimpleNamespace(query='test', from_user=SimpleNamespace(language_code='en-US'), answer=AsyncMock())
                    await inline_query(SimpleNamespace(inline_query=inline), SimpleNamespace(bot_data={'itunes': client}))
                    self.assertEqual(inline.answer.call_args.args[0], [])

    async def test_search_cache_is_separate_for_each_storefront(self):
        calls = []
        valid = {'trackId': 123, 'trackName': 'Song', 'artistName': 'Artist', 'trackViewUrl': 'https://music.apple.com/song/123'}

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={'results': [valid]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = ItunesClient(http=http)
            self.addAsyncCleanup(client.aclose)
            self.assertEqual((await client.search('test', 'US'))[0].id, '123')
            await client.search('TEST', 'US')
            await client.search('test', 'GB')
        self.assertEqual(len(calls), 2)
