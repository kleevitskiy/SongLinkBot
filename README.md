# SongLinkBot

Telegram bot that finds streaming links with [MusicLink API v2](https://musiclink.one/docs) and searches tracks with iTunes.

Requires Python 3.12+. Install the pinned dependencies in an isolated environment:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Set `TELEGRAM_BOT_TOKEN` and `MUSICLINK_API_KEY`, then run:

```sh
.venv/bin/python SongLinkBot.py
```

The tokens can also be passed as the first and second command-line arguments. Get an active MusicLink API key from the [dashboard](https://musiclink.one/dashboard).

The bot processes up to 8 Telegram updates concurrently. `CONCURRENT_UPDATES` sets a limit between 1 and 64. MusicLink requests share a rolling-window limiter: `MUSICLINK_PER_SECOND=1` and `MUSICLINK_PER_MINUTE=10` by default (the Free plan). Adjust these only to match your account's plan; the allowance is shared with any other applications using that account. HTTP clients are reused and closed at shutdown.

Successful lookups are cached in memory for `RESOLVE_CACHE_TTL_SECONDS=300`, with at most `RESOLVE_CACHE_SIZE=512` entries. Simultaneous lookups of the same normalized input share one request. Failed lookups are not cached. iTunes searches have a separate 60-second cache that includes the country in its key. Caches are cleared on restart.

MusicLink network and server failures are retried up to three attempts with a 45-second total deadline. Short `Retry-After` delays are respected; longer delays pause the shared limiter and return a busy response immediately. Monthly quota errors and invalid credentials are not retried. Authentication failures, quota exhaustion, busy responses, timeouts and missing results produce separate user messages. iTunes responses are validated before creating inline results.

Startup preserves pending Telegram events. For inline queries, only the newest received query per user is processed; queries that have waited locally for more than 10 seconds are skipped. Searches have a maximum four-second response budget. Telegram does not include a creation timestamp in inline queries, so queries already expired before receipt are detected when Telegram rejects the answer. Ordinary messages are not discarded by this policy.

MusicLink requests use `GET https://api.musiclink.one/v2/resolve` with `q`, Bearer authentication and a 30-second timeout. Supported URLs are passed intact so MusicLink can identify songs, albums, artists and short share links. ISRCs (including dashed codes) and album UPCs are also accepted. Streaming links are read from `data[0].platforms`.

Run the integration tests without contacting Telegram or MusicLink:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

To run with Docker, copy `.env.example` to `.env`, fill in both credentials, and start:

```sh
docker compose up --build -d
docker compose logs --tail 50 bot
```

Compose loads `.env` automatically. It is ignored by Git and excluded from the Docker build context. Stop any previous standalone instance using the same bot token before starting Compose, so only one instance polls Telegram. An existing standalone container can also use the new image with the same two positional credential arguments; the entry point uses an absolute path.

The Dockerfile pins the official Python base image by digest and installs all runtime dependencies at fixed versions. The runtime runs as an unprivileged user. Compose additionally uses a read-only filesystem, drops Linux capabilities, rotates logs and allows 60 seconds for graceful shutdown.

Build and run the test stage before deploying an update:

```sh
docker build --target test -t songlinkbot:test .
docker compose up --build -d
```

GitHub Actions runs the same test stage on pushes and pull requests. When updating dependencies, update `requirements.txt` and the base-image digest deliberately, then rebuild the test stage.

The implementation is split into `config.py` (runtime settings), `clients.py` (API calls and failures), `resolver.py` (input normalization and cached resolution), `cache.py` (bounded shared lookups), `handlers.py` (Telegram presentation), `scheduling.py` (inline-query freshness), and `log_setup.py` (credential redaction). `SongLinkBot.py` assembles these components and manages their lifecycle.
