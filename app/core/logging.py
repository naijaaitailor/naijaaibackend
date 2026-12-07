import logging
from urllib.parse import urlsplit, urlunsplit


class _ShareCapabilityRedactionFilter(logging.Filter):
    """Keep time-limited design-link signatures out of Uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            arguments = list(record.args)
            for index, value in enumerate(arguments):
                if isinstance(value, str) and "/ai-designs/shared/" in value and "?" in value:
                    parsed = urlsplit(value)
                    arguments[index] = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "share=[REDACTED]", parsed.fragment))
            record.args = tuple(arguments)
        return True


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _ShareCapabilityRedactionFilter) for item in access_logger.filters):
        access_logger.addFilter(_ShareCapabilityRedactionFilter())
