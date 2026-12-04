# SongLinkBot

Telegram bot that finds streaming links with [MusicLink API v2](https://musiclink.one/docs) and searches tracks with iTunes.

Requires Python 3.9+, `httpx` and `python-telegram-bot` 20+.

Set `TELEGRAM_BOT_TOKEN` and `MUSICLINK_API_KEY`, then run:

```sh
python3 SongLinkBot.py
```

The tokens can also be passed as the first and second command-line arguments. Get an active MusicLink API key from the [dashboard](https://musiclink.one/dashboard).

MusicLink requests use `GET https://api.musiclink.one/v2/resolve` with `q`, `platform`, Bearer authentication and a 30-second timeout. Streaming links are read from `data[0].platforms`.

Run the integration tests without contacting Telegram or MusicLink:

```sh
python3 -m unittest discover -s tests -v
```
