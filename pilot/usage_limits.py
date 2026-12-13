"""Recognize temporary provider limits, not billing or context errors."""

import re
import time


def is_usage_limit(error: str) -> bool:
    error = error.partition("\n\nDetails:")[0]
    if re.search(r"insufficient.quota|insufficient credits|billing hard limit|payment required|context.length", error, re.I):
        return False
    return bool(re.search(
        r"(?:usage|rate|weekly|session|5.hour|message)[ _-]limit|too many requests|\b429\b|quota exceeded",
        error, re.I,
    ))


def seconds_to_retry() -> float:
    return 300 - time.time() % 300
