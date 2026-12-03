"""HTTP retry timing shared by the standalone collector and cloud adapter."""

import math
import time
from email.utils import parsedate_to_datetime


def retry_after_seconds(value: str) -> float:
    try:
        seconds = float(value)
        return max(0.0, seconds) if math.isfinite(seconds) else 0.0
    except ValueError:
        try:
            stamp = parsedate_to_datetime(value)
            return max(0.0, stamp.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return 0.0
