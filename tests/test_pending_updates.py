import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from telegram.error import BadRequest

from SongLinkBot import main
from config import Settings
from handlers import inline_query
from scheduling import UpdateQueue


def query(identifier='one', text='test'):
    return SimpleNamespace(id=identifier, query=text, from_user=SimpleNamespace(id=123, language_code='en-US'), answer=AsyncMock())


class PendingUpdateTests(unittest.IsolatedAsyncioTestCase):
    def test_startup_keeps_pending_telegram_events(self):
        app = Mock()
        with patch('SongLinkBot.Settings.load', return_value=Settings('123:token', 'key')):
            with patch('SongLinkBot.build_application', return_value=app):
                main()
        app.run_polling.assert_called_once_with(drop_pending_updates=False)

    async def test_old_inline_queries_are_skipped_but_message_is_kept(self):
        now = [0.0]
        queue = UpdateQueue(clock=lambda: now[0])
        inline = query()
        message = SimpleNamespace(inline_query=None, message=object())
        queue.put_nowait(SimpleNamespace(inline_query=inline))
        queue.put_nowait(message)
        now[0] = 11
        itunes = SimpleNamespace(search=AsyncMock())
        await inline_query(SimpleNamespace(inline_query=inline), SimpleNamespace(bot_data={'update_queue': queue, 'itunes': itunes}))
        itunes.search.assert_not_awaited()
        inline.answer.assert_not_awaited()
        await queue.get()
        self.assertIs(await queue.get(), message)

    async def test_only_latest_query_for_a_user_is_searched(self):
        queue = UpdateQueue()
        old, new = query('old'), query('new')
        for inline in (old, new):
            queue.put_nowait(SimpleNamespace(inline_query=inline))
        itunes = SimpleNamespace(search=AsyncMock(return_value=[]))
        context = SimpleNamespace(bot_data={'update_queue': queue, 'itunes': itunes})
        await inline_query(SimpleNamespace(inline_query=old), context)
        await inline_query(SimpleNamespace(inline_query=new), context)
        old.answer.assert_not_awaited()
        new.answer.assert_awaited_once()
        itunes.search.assert_awaited_once()

    async def test_superseded_query_is_not_answered_after_search_finishes(self):
        queue = UpdateQueue()
        old, new = query('old'), query('new')
        queue.put_nowait(SimpleNamespace(inline_query=old))

        async def search(*args):
            queue.put_nowait(SimpleNamespace(inline_query=new))
            return []

        context = SimpleNamespace(bot_data={'update_queue': queue, 'itunes': SimpleNamespace(search=search)})
        await inline_query(SimpleNamespace(inline_query=old), context)
        old.answer.assert_not_awaited()

    async def test_inline_search_timeout_still_answers_query(self):
        inline = query()
        never = asyncio.Event()
        itunes = SimpleNamespace(search=AsyncMock(side_effect=lambda *args: never.wait()))

        async def wait(*args):
            await never.wait()

        itunes.search.side_effect = wait
        with patch('handlers.inline_budget', return_value=0.01):
            await inline_query(SimpleNamespace(inline_query=inline), SimpleNamespace(bot_data={'itunes': itunes}))
        self.assertEqual(inline.answer.call_args.args[0], [])

    async def test_expired_query_errors_are_ignored_but_other_bad_requests_propagate(self):
        for description in ('Query is too old and response timeout expired', 'Query_id_invalid'):
            inline = query(text='')
            inline.answer.side_effect = BadRequest(description)
            await inline_query(SimpleNamespace(inline_query=inline), SimpleNamespace(bot_data={}))
        inline.answer.side_effect = BadRequest('Unrelated failure')
        with self.assertRaises(BadRequest):
            await inline_query(SimpleNamespace(inline_query=inline), SimpleNamespace(bot_data={}))
