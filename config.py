"""Настройки из config.env (KEY=VALUE). Переменные окружения имеют приоритет."""

import os
import re
from dataclasses import dataclass
from datetime import timedelta, timezone, tzinfo
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_id: int
    tz: tzinfo
    data_dir: Path
    default_before: tuple[int, ...]


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def _parse_tz(value: str) -> tzinfo:
    """«Europe/Moscow» (нужен пакет tzdata) или фиксированный сдвиг «+03:00»."""
    if m := re.fullmatch(r"([+-])(\d{1,2})(?::?(\d{2}))?", value):
        offset = timedelta(hours=int(m[2]), minutes=int(m[3] or 0))
        return timezone(-offset if m[1] == "-" else offset)
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(value)
    except Exception as e:
        raise SystemExit(f"Не могу загрузить часовой пояс {value!r} ({e}). "
                         "Поставь tzdata (pip install tzdata) или укажи сдвиг, например TIMEZONE=+03:00")


def load_config() -> Config:
    env = _read_env_file(Path(os.environ.get("NOTIFY_BOT_CONFIG", BASE_DIR / "config.env")))

    def get(key: str, default: str | None = None) -> str:
        value = os.environ.get(key) or env.get(key) or default
        if value is None:
            raise SystemExit(f"Не задан {key} в config.env")
        return value

    before = get("DEFAULT_BEFORE", "")
    return Config(
        bot_token=get("BOT_TOKEN"),
        owner_id=int(get("OWNER_ID")),
        # Не TZ: эту переменную окружения использует сама система (на OpenWrt там POSIX-строка вроде MSK-3)
        tz=_parse_tz(get("TIMEZONE", "Europe/Moscow")),
        data_dir=Path(get("DATA_DIR", str(BASE_DIR / "data"))),
        default_before=tuple(int(x) for x in before.replace(",", " ").split()),
    )
