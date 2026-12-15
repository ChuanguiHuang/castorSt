"""Project paths for local collection and archive commands."""

import math
import os
from pathlib import Path

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[3]


def data_root():
    value = os.getenv("CASTOR_DATA_ROOT") or dotenv_values(ROOT / ".env").get("CASTOR_DATA_ROOT")
    return (ROOT / Path(value or "data").expanduser()).resolve()


def history_pause():
    name = "CASTOR_CLS_HISTORY_PAUSE"
    value = os.getenv(name) or dotenv_values(ROOT / ".env").get(name, "0.2")
    try:
        seconds = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须为正数，单位为秒") from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{name} 必须为有限正数，单位为秒")
    return seconds
