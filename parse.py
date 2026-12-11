"""Разбор даты и времени из текста.

Понимает: «завтра 18:00», «25.12 10:30», «25 декабря в 9», «в пятницу в 7 вечера»,
«через 2 ч», «через полчаса», «через 3 дня в 10:00», «18:30», «вечером».
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

WEEKDAYS = {
    "пн": 0, "понедельник": 0,
    "вт": 1, "вторник": 1,
    "ср": 2, "среда": 2, "среду": 2,
    "чт": 3, "четверг": 3,
    "пт": 4, "пятница": 4, "пятницу": 4,
    "сб": 5, "суббота": 5, "субботу": 5,
    "вс": 6, "воскресенье": 6,
}
MONTHS = [re.compile(p) for p in (
    r"^янв", r"^фев", r"^мар", r"^апр", r"^ма[йя]$", r"^июн",
    r"^июл", r"^авг", r"^сен", r"^окт", r"^ноя", r"^дек",
)]
DAY_WORDS = {"сегодня": 0, "завтра": 1, "послезавтра": 2}
DAY_PARTS = {"утром": time(9), "днем": time(14), "вечером": time(19)}
HOUR_SUFFIXES = {"утра", "дня", "вечера", "ночи", "ч", "час", "часа", "часов"}
PREPOSITIONS = {"в", "во", "на"}

HM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
DATE_RE = re.compile(r"^(\d{1,2})[./](\d{1,2})(?:[./](\d{4}|\d{2}))?$")
NUM_RE = re.compile(r"^\d+(?:[.,]\d+)?$")
NUM_UNIT_RE = re.compile(r"^(\d+(?:[.,]\d+)?)([а-я]+)$")


@dataclass
class When:
    day: date | None = None
    at: time | None = None
    delta: timedelta | None = None  # «через …»


class _Fail(Exception):
    pass


def _set(w: When, field: str, value) -> None:
    if getattr(w, field) is not None:
        raise _Fail
    setattr(w, field, value)


def _unit_minutes(word: str) -> int | None:
    if word in ("м", "мин") or word.startswith("минут"):
        return 1
    if word == "ч" or word.startswith("час"):
        return 60
    if word in ("д", "дн", "день", "дня", "дней"):
        return 24 * 60
    if word == "нед" or word.startswith("недел"):
        return 7 * 24 * 60
    return None


def _duration(toks: list[str], j: int, bare_unit: bool) -> tuple[timedelta | None, int]:
    """«2 ч», «2ч 30 мин», «полчаса», а после «через» и просто «час», «неделю»."""
    total, used = 0.0, 0
    while j + used < len(toks):
        t = toks[j + used]
        nxt = toks[j + used + 1] if j + used + 1 < len(toks) else None
        if t == "полчаса":
            total, used = total + 30, used + 1
        elif (m := NUM_UNIT_RE.match(t)) and (unit := _unit_minutes(m[2])):
            total, used = total + float(m[1].replace(",", ".")) * unit, used + 1
        elif NUM_RE.match(t) and nxt and (unit := _unit_minutes(nxt)):
            total, used = total + float(t.replace(",", ".")) * unit, used + 2
        elif bare_unit and used == 0 and (unit := _unit_minutes(t)):
            total, used = unit, 1
        else:
            break
    if not used or total <= 0:
        return None, 0
    return timedelta(minutes=round(total)), used


def _time_with_suffix(w: When, h: int, m: int, toks: list[str], j: int) -> int:
    """Ставит время; съедает «утра/вечера/часов» после него. Возвращает следующий индекс."""
    suffix = toks[j] if j < len(toks) else None
    if suffix in HOUR_SUFFIXES:
        if suffix in ("дня", "вечера") and h < 12:
            h += 12
        elif suffix in ("утра", "ночи") and h == 12:
            h = 0
        j += 1
    if h > 23 or m > 59:
        raise _Fail
    _set(w, "at", time(h, m))
    return j


def _future_date(today: date, day: int, month: int, year: int | None) -> date:
    try:
        d = date(year or today.year, month, day)
        if year is None and d < today:
            d = date(today.year + 1, month, day)
    except ValueError:
        raise _Fail
    return d


def _month(word: str | None) -> int | None:
    if word:
        for i, rx in enumerate(MONTHS):
            if rx.match(word):
                return i + 1
    return None


def _step(toks: list[str], i: int, w: When, today: date, strict: bool) -> int:
    t = toks[i]
    nxt = toks[i + 1] if i + 1 < len(toks) else None

    if t == "через":
        delta, used = _duration(toks, i + 1, bare_unit=True)
        if delta is None:
            raise _Fail
        _set(w, "delta", delta)
        return i + 1 + used
    if not strict:
        delta, used = _duration(toks, i, bare_unit=False)
        if delta is not None:
            _set(w, "delta", delta)
            return i + used

    if t in DAY_WORDS:
        _set(w, "day", today + timedelta(days=DAY_WORDS[t]))
        return i + 1
    if t in WEEKDAYS:
        ahead = (WEEKDAYS[t] - today.weekday()) % 7 or 7
        _set(w, "day", today + timedelta(days=ahead))
        return i + 1
    if t in PREPOSITIONS:
        if nxt is None:
            raise _Fail
        if nxt.isdigit():  # «в 15», «в 7 вечера»
            return _time_with_suffix(w, int(nxt), 0, toks, i + 2)
        return i + 1  # «в пятницу», «в 15:30», «на завтра»
    if m := HM_RE.match(t):
        return _time_with_suffix(w, int(m[1]), int(m[2]), toks, i + 1)
    if m := DATE_RE.match(t):
        a, b, year = int(m[1]), int(m[2]), m[3]
        if year is None and b > 12 and "." in t:  # «18.30» — это время, а не дата
            return _time_with_suffix(w, a, b, toks, i + 1)
        if year is not None:
            year = int(year) + (2000 if len(year) == 2 else 0)
        _set(w, "day", _future_date(today, a, b, year))
        return i + 1
    if t.isdigit() and (month := _month(nxt)):  # «25 декабря [2027]»
        year = None
        j = i + 2
        if j < len(toks) and re.fullmatch(r"\d{4}", toks[j]):
            year, j = int(toks[j]), j + 1
        _set(w, "day", _future_date(today, int(t), month, year))
        return j
    if t in DAY_PARTS:
        _set(w, "at", DAY_PARTS[t])
        return i + 1
    if t.isdigit() and not strict:  # просто «15» — это 15:00
        return _time_with_suffix(w, int(t), 0, toks, i + 1)
    raise _Fail


def _tokenize(text: str) -> list[str]:
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[,;!?()]", " ", text)
    return [t.rstrip(".") for t in text.split() if t.rstrip(".")]


def parse(text: str, today: date, strict: bool = False) -> When | None:
    """Весь текст должен быть датой/временем, иначе None.

    strict=True — для поиска даты внутри текста напоминания: голые числа («2», «2 ч»)
    не считаются временем, иначе «купить 2 хлеба» превратится в 2:00.
    """
    toks = _tokenize(text)
    if not toks:
        return None
    w = When()
    try:
        i = 0
        while i < len(toks):
            i = _step(toks, i, w, today, strict)
    except _Fail:
        return None
    if w.day is None and w.at is None and w.delta is None:
        return None
    if w.delta is not None and w.day is not None:
        return None
    return w


def resolve(w: When, now: datetime, base_day: date | None = None) -> tuple[datetime | None, date | None]:
    """-> (точный момент, None) или (None, день, для которого ещё нужно время)."""
    tz = now.tzinfo
    if w.delta is not None:
        target = now + w.delta
        if w.at is None:
            return target.replace(second=0, microsecond=0), None
        return datetime.combine(target.date(), w.at, tzinfo=tz), None
    day = w.day or base_day
    if w.at is None:
        return None, day
    if day is None:
        dt = datetime.combine(now.date(), w.at, tzinfo=tz)
        if dt <= now:
            dt = datetime.combine(now.date() + timedelta(days=1), w.at, tzinfo=tz)
        return dt, None
    return datetime.combine(day, w.at, tzinfo=tz), None


def split_text(raw: str, today: date) -> tuple[str, When | None]:
    """«Позвонить маме завтра в 18:00» -> («Позвонить маме», завтра 18:00).

    Дату ищем в конце или в начале однострочного текста.
    """
    words = raw.split()
    if "\n" in raw.strip() or len(words) < 2:
        return raw.strip(), None
    candidates = [(words[:i], words[i:]) for i in range(1, len(words))]  # самый длинный хвост первым
    candidates += [(words[j:], words[:j]) for j in range(len(words) - 1, 0, -1)]  # самая длинная голова
    for text_words, date_words in candidates:
        w = parse(" ".join(date_words), today, strict=True)
        if w and parse(" ".join(text_words), today, strict=True) is None:
            return " ".join(text_words), w
    return raw.strip(), None
