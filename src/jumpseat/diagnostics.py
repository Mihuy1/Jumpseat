"""What may be logged about an error nobody expected: its type and where it happened.

An error's message can hold a key, a token or a signed download address, so it is never logged."""
from __future__ import annotations

import errno
import logging
import re

# A query string is where a download address carries its signature.
_QUERY = re.compile(r"""\?[^\s'"<>()]*=[^\s'"<>()]*""")
# Hugging Face logs the address it is retrying.
_HUB_LOGGERS = ("huggingface_hub.utils._http", "huggingface_hub.file_download")


class Redacted(Exception):
    """Stands in for an error in a log. Its message is the type of that error."""


def redacted(error: BaseException) -> BaseException:
    """For `exc_info`: the same stack, without the message or anything the error came from."""
    return Redacted(type(error).__name__).with_traceback(error.__traceback__)


def disk_full(error: BaseException | None) -> bool:
    """Whether the disk, or what the user may use of it, ran out somewhere behind `error`."""
    codes = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}
    # The Hub's Xet transfer is native code, which puts the operating system's words in its message.
    words = ("No space left on device", "not enough space on the disk")
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, OSError) and error.errno in codes:
            return True
        if any(word in str(error) for word in words):
            return True
        error = error.__cause__ or error.__context__
    return False


def _without_queries(record: logging.LogRecord) -> bool:
    record.msg, record.args = _QUERY.sub("?<redacted>", record.getMessage()), ()
    return True


def redact_hub_logs() -> None:
    """Takes the signatures out of what Hugging Face logs. Safe to call again."""
    for name in _HUB_LOGGERS:
        logging.getLogger(name).addFilter(_without_queries)  # adds the same one only once
