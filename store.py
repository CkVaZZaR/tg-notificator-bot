"""Напоминания в JSON-файле и расчёт повторов."""

import calendar
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path

REPEATS = {
    "none": "Не повторять",
    "daily": "Каждый день",
    "weekdays": "По будням",
    "weekly": "Каждую неделю",
    "monthly": "Каждый месяц",
    "yearly": "Каждый год",
}


def write_json(path: Path, payload: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)  # заменяем файл целиком


@dataclass
class Reminder:
    id: int
    text: str
    at: datetime  # ближайшее срабатывание
    repeat: str = "none"
    before: list[int] = field(default_factory=list)  # «заранее», минуты
    sent_before: list[int] = field(default_factory=list)  # какие «заранее» уже отправлены для текущего `at`
    snooze_at: datetime | None = None
    done_at: datetime | None = None  # разовое уже сработало
    anchor_day: int = 0  # день месяца для «каждый месяц/год» (31-е в коротких месяцах -> последний день)

    @property
    def done(self) -> bool:
        return self.done_at is not None

    def next_event(self) -> datetime | None:
        """Ближайший момент, когда планировщику надо что-то отправить."""
        times = [self.snooze_at] if self.snooze_at else []
        if not self.done:
            times.append(self.at)
            times += [self.at - timedelta(minutes=m) for m in self.before if m not in self.sent_before]
        return min(times, default=None)

    def sort_key(self) -> datetime:
        return min(t for t in (self.snooze_at, None if self.done else self.at) if t)


def _add_months(d: date, months: int, anchor_day: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y += d.year
    m += 1
    return date(y, m, min(anchor_day, calendar.monthrange(y, m)[1]))


def next_occurrence(rem: Reminder, after: datetime, tz: tzinfo) -> datetime:
    wall = rem.at.astimezone(tz)
    d, t = wall.date(), wall.time()
    anchor = rem.anchor_day or d.day
    while True:
        if rem.repeat == "daily":
            d += timedelta(days=1)
        elif rem.repeat == "weekdays":
            d += timedelta(days=1)
            while d.weekday() >= 5:
                d += timedelta(days=1)
        elif rem.repeat == "weekly":
            d += timedelta(days=7)
        elif rem.repeat == "monthly":
            d = _add_months(d, 1, anchor)
        elif rem.repeat == "yearly":
            d = _add_months(d, 12, anchor)
        else:
            raise ValueError(f"не повторяется: {rem.repeat}")
        candidate = datetime.combine(d, t, tzinfo=tz)
        if candidate > after:
            return candidate


class Store:
    def __init__(self, path: Path, tz: tzinfo, default_before: tuple[int, ...]):
        self.path = path
        self.tz = tz
        self.default_before = list(default_before)
        self.items: dict[int, Reminder] = {}
        self.next_id = 1

    def load(self) -> None:
        if not self.path.exists():
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.next_id = raw["next_id"]
        for item in raw["reminders"]:
            for key in ("at", "snooze_at", "done_at"):
                if item.get(key):
                    item[key] = datetime.fromisoformat(item[key]).astimezone(self.tz)
            rem = Reminder(**item)
            self.items[rem.id] = rem

    def save(self) -> None:
        def encode(rem: Reminder) -> dict:
            data = asdict(rem)
            for key in ("at", "snooze_at", "done_at"):
                if data[key]:
                    data[key] = data[key].isoformat()
            return data

        payload = {"next_id": self.next_id, "reminders": [encode(r) for r in self.items.values()]}
        write_json(self.path, payload)

    def add(self, text: str, at: datetime, now: datetime) -> Reminder:
        rem = Reminder(id=self.next_id, text=text, at=at, before=list(self.default_before))
        self.next_id += 1
        self.reschedule(rem, at, now)
        self.items[rem.id] = rem
        return rem

    def get(self, rid: int) -> Reminder | None:
        return self.items.get(rid)

    def delete(self, rid: int) -> None:
        self.items.pop(rid, None)

    def visible(self) -> list[Reminder]:
        """Что показывать в списке: будущие и отложенные."""
        return sorted((r for r in self.items.values() if not r.done or r.snooze_at), key=Reminder.sort_key)

    @staticmethod
    def reschedule(rem: Reminder, at: datetime, now: datetime) -> None:
        rem.at = at
        rem.anchor_day = at.day
        rem.done_at = None
        rem.snooze_at = None
        Store._mark_past_before(rem, now)

    @staticmethod
    def set_before(rem: Reminder, before: list[int], now: datetime) -> None:
        rem.before = sorted(set(before), reverse=True)
        Store._mark_past_before(rem, now)

    @staticmethod
    def _mark_past_before(rem: Reminder, now: datetime) -> None:
        # «за 1 день» у напоминания через час уже не отправляем
        rem.sent_before = [m for m in rem.before if rem.at - timedelta(minutes=m) <= now]

    def fired(self, rem: Reminder, now: datetime) -> None:
        """Основное срабатывание прошло: двигаем повтор или помечаем разовое выполненным."""
        if rem.repeat == "none":
            rem.done_at = now
            return
        rem.at = next_occurrence(rem, now, self.tz)
        self._mark_past_before(rem, now)
