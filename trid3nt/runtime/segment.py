"""Run segment controls and their units."""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Any

from trid3nt.errors import DeclarationError


def seconds(value: Any, name: str) -> float:
    """Read a positive number of seconds or an explicit duration string."""
    import pandas as pd

    try:
        if isinstance(value, bool):
            raise ValueError
        result = float(value.total_seconds()) if isinstance(value, timedelta) else (
            float(pd.Timedelta(value).total_seconds()) if isinstance(value, str) else float(value))
        if not math.isfinite(result) or result <= 0:
            raise ValueError
        return result
    except (TypeError, ValueError, OverflowError) as exc:
        raise DeclarationError(f"{name} needs a positive duration in seconds or a duration such as '6h'.",
                               error_code="SEGMENT_TIME_INVALID") from exc
