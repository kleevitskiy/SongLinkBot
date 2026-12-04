# SongLinkBot

Telegram bot that finds streaming links with [MusicLink API v2](https://musiclink.one/docs) and searches tracks with iTunes.

Requires Python 3.9+, `httpx` and `python-telegram-bot` 20+.

Set `TELEGRAM_BOT_TOKEN` and `MUSICLINK_API_KEY`, then run:

```sh
python3 SongLinkBot.py
```

The tokens can also be passed as the first and second command-line arguments. Get an active MusicLink API key from the [dashboard](https://musiclink.one/dashboard).

The bot processes up to 8 Telegram updates concurrently. `CONCURRENT_UPDATES` sets a limit between 1 and 64. MusicLink requests share a rolling-window limiter: `MUSICLINK_PER_SECOND=1` and `MUSICLINK_PER_MINUTE=10` by default (the Free plan). Adjust these only to match your account's plan; the allowance is shared with any other applications using that account. HTTP clients are reused and closed at shutdown.

Successful lookups are cached in memory for `RESOLVE_CACHE_TTL_SECONDS=300`, with at most `RESOLVE_CACHE_SIZE=512` entries. Simultaneous lookups of the same normalized input share one request. Failed lookups are not cached. iTunes searches have a separate 60-second cache that includes the country in its key. Caches are cleared on restart.

MusicLink network and server failures are retried up to three attempts with a 45-second total deadline. Short `Retry-After` delays are respected; longer delays pause the shared limiter and return a busy response immediately. Monthly quota errors and invalid credentials are not retried. Authentication failures, quota exhaustion, busy responses, timeouts and missing results produce separate user messages. iTunes responses are validated before creating inline results.

Startup preserves pending Telegram events. For inline queries, only the newest received query per user is processed; queries that have waited locally for more than 10 seconds are skipped. Searches have a maximum four-second response budget. Telegram does not include a creation timestamp in inline queries, so queries already expired before receipt are detected when Telegram rejects the answer. Ordinary messages are not discarded by this policy.

MusicLink requests use `GET https://api.musiclink.one/v2/resolve` with `q`, Bearer authentication and a 30-second timeout. Supported URLs are passed intact so MusicLink can identify songs, albums, artists and short share links. ISRCs (including dashed codes) and album UPCs are also accepted. Streaming links are read from `data[0].platforms`.

Run the integration tests without contacting Telegram or MusicLink:

```sh
python3 -m unittest discover -s tests -v
```
