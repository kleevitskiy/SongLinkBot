import io
import logging
import unittest

from log_setup import RedactingFormatter, configure_logging


class LoggingTests(unittest.TestCase):
    def test_credentials_are_redacted_from_messages_and_tracebacks(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(RedactingFormatter(("123:fake-token", "fake-api-key")))
        logger = logging.Logger("test", logging.DEBUG)
        logger.addHandler(handler)
        try:
            raise RuntimeError("Authorization: Bearer fake-api-key")
        except RuntimeError:
            logger.exception("Request to https://api.telegram.org/bot123:fake-token/getMe failed")
        output = stream.getvalue()
        self.assertNotIn("123:fake-token", output)
        self.assertNotIn("fake-api-key", output)
        self.assertIn("RuntimeError", output)
        self.assertIn("[REDACTED]", output)

    def test_unregistered_telegram_token_is_redacted(self):
        record = logging.LogRecord("httpx", logging.INFO, "", 1,
                                   "POST https://api.telegram.org/bot999:unknown/getMe", (), None)
        self.assertNotIn("999:unknown", RedactingFormatter().format(record))

    def test_http_request_info_logging_is_disabled(self):
        configure_logging()
        self.assertFalse(logging.getLogger("httpx").isEnabledFor(logging.INFO))
        self.assertFalse(logging.getLogger("httpcore").isEnabledFor(logging.INFO))
