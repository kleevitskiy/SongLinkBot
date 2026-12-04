"""Logging configuration that keeps credentials out of emitted log lines."""

import logging
import re


class RedactingFormatter(logging.Formatter):
    def __init__(self, secrets=()):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.secrets = tuple(sorted({value for value in secrets if value}, key=len, reverse=True))

    def format(self, record):
        output = super().format(record)
        for secret in self.secrets:
            output = output.replace(secret, "[REDACTED]")
        return re.sub(r"(api\.telegram\.org/bot)[^/\s]+", r"\1[REDACTED]", output)


def configure_logging(secrets=()):
    logging.basicConfig(level=logging.INFO)
    formatter = RedactingFormatter(secrets)
    for handler in logging.getLogger().handlers:
        handler.setFormatter(formatter)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
