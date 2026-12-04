import unittest
from urllib.parse import quote

from resolver import MusicInput, parse_music_input


class InputTests(unittest.TestCase):
    def test_api_receives_supported_urls_without_losing_entity_type(self):
        urls = (
            'https://open.spotify.com/album/4aawyAB9vmqN3uQ7FjRGT',
            'https://open.spotify.com/artist/0OdUWJ0sBjDrqHygGUXeCF',
            'https://open.spotify.com/intl-ru/track/4cOdK2wGLETKBW3PvgPWqT?si=share',
            'https://music.apple.com/us/album/example/123',
            'https://music.apple.com/us/album/example/123?i=456',
            'https://spotify.link/example',
            'https://link.deezer.com/example',
            'https://on.soundcloud.com/example',
            'https://apple.co/example',
            'https://youtu.be/dQw4w9WgXcQ',
            'https://music.youtube.com/watch?v=dQw4w9WgXcQ',
            'https://artist.bandcamp.com/album/example',
        )
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(parse_music_input(url), MusicInput(url))

    def test_isrc_upc_spotify_uris_and_schemeless_urls(self):
        for isrc in ('GB-ARL-06-00786', 'gbarl0600786', ' GBARL0600786 '):
            self.assertEqual(parse_music_input(isrc), MusicInput('GBARL0600786'))
        self.assertEqual(parse_music_input('0724384960650'), MusicInput('0724384960650'))
        self.assertEqual(parse_music_input('spotify:album:abc123'), MusicInput('https://open.spotify.com/album/abc123'))
        self.assertEqual(parse_music_input('open.spotify.com/track/abc123'), MusicInput('https://open.spotify.com/track/abc123'))

    def test_malformed_and_untrusted_inputs_do_not_raise(self):
        for value in (
            '', 'https://[', 'https://music.apple.com:invalid/song/123',
            'https://evilmusic.apple.com/song/123', 'https://music.apple.com.evil.test/song/123',
            'https://user:password@open.spotify.com/track/abc', 'javascript:alert(1)',
            'ftp://open.spotify.com/track/abc', 'https://open.spotify.com/track/a b',
            'https://open.spotify.com/track/' + 'a' * 2048,
        ):
            with self.subTest(value=value):
                self.assertIsNone(parse_music_input(value))

    def test_legacy_and_new_wrappers_are_bounded(self):
        source = 'https://open.spotify.com/album/abc123'
        self.assertEqual(parse_music_input('https://ml.jadquir.com/?q=' + quote(source, safe='')), MusicInput(source))
        wrapped = source
        for _ in range(6):
            wrapped = 'https://musiclink.one/resolve?q=' + quote(wrapped, safe='')
        self.assertIsNone(parse_music_input(wrapped))
