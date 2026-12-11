"""Тексты и инлайн-клавиатуры: календарь, выбор времени, карточка напоминания."""

import calendar
from datetime import date, datetime, timedelta
from html import escape

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from store import REPEATS, Reminder

WD = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WD_ACC = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]
MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
          "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря"]

QUICK_TIMES = [(8, 0), (9, 0), (10, 0), (12, 0), (15, 0), (18, 0), (20, 0), (21, 0)]
BEFORE_OPTIONS = [15, 30, 60, 180, 24 * 60, 3 * 24 * 60, 7 * 24 * 60]
SNOOZE_OPTIONS = [(15, "+15 мин"), (60, "+1 ч"), (180, "+3 ч"), (24 * 60, "Завтра")]
REPEAT_KEYS = list(REPEATS)


class Pick(CallbackData, prefix="p"):
    """Выбор даты/времени. v зависит от a: номер месяца, ordinal дня, минуты…"""
    a: str
    v: int = 0


class CardCb(CallbackData, prefix="r"):
    a: str
    id: int = 0
    v: int = 0


class PingCb(CallbackData, prefix="s"):
    id: int
    v: int  # >0 — отложить на v минут, 0 — готово, -1 — выбрать время


class AdminCb(CallbackData, prefix="admin"):
    a: str
    id: int = 0


def btn(text: str, cb: CallbackData) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=cb.pack())


def chunk(items: list, size: int) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def kb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r])


NOOP = Pick(a="noop")


# ---------- форматирование ----------

def fmt_day(d: date, today: date) -> str:
    if d == today:
        return "сегодня"
    if d == today + timedelta(days=1):
        return "завтра"
    if d == today + timedelta(days=2):
        return "послезавтра"
    s = f"{WD[d.weekday()]}, {d.day} {MONTHS_GEN[d.month - 1]}"
    return s if d.year == today.year else f"{s} {d.year}"


def fmt_dt(dt: datetime, now: datetime) -> str:
    return f"{fmt_day(dt.date(), now.date())}, {dt:%H:%M}"


def fmt_short(dt: datetime, now: datetime) -> str:
    d, today = dt.date(), now.date()
    if d == today:
        return f"{dt:%H:%M}"
    if d == today + timedelta(days=1):
        return f"завтра {dt:%H:%M}"
    return f"{dt:%d.%m}{'' if d.year == today.year else dt.strftime('.%y')} {dt:%H:%M}"


def fmt_duration(minutes: int) -> str:
    if minutes % (7 * 24 * 60) == 0:
        n = minutes // (7 * 24 * 60)
        return "неделю" if n == 1 else f"{n} нед"
    if minutes % (24 * 60) == 0:
        n = minutes // (24 * 60)
        return {1: "1 день", 2: "2 дня", 3: "3 дня", 4: "4 дня"}.get(n, f"{n} дней")
    if minutes % 60 == 0:
        return f"{minutes // 60} ч"
    return f"{minutes} мин"


def fmt_repeat(rem: Reminder) -> str:
    if rem.repeat == "weekly":
        return f"Каждую неделю, в {WD_ACC[rem.at.weekday()]}"
    if rem.repeat == "monthly":
        return f"Каждый месяц, {rem.anchor_day}-го"
    if rem.repeat == "yearly":
        return f"Каждый год, {rem.anchor_day} {MONTHS_GEN[rem.at.month - 1]}"
    return REPEATS[rem.repeat]


def card_text(rem: Reminder, now: datetime, header: str = "") -> str:
    lines = [header] if header else []
    lines.append(f"🔔 <b>{escape(rem.text)}</b>\n")
    if rem.done:
        lines.append(f"✔️ Уже сработало ({fmt_dt(rem.at, now)})")
    else:
        lines.append(f"📅 {fmt_dt(rem.at, now)}")
    if rem.repeat != "none":
        lines.append(f"🔁 {fmt_repeat(rem)}")
    if rem.before:
        lines.append("⏰ Заранее: " + ", ".join(f"за {fmt_duration(m)}" for m in rem.before))
    if rem.snooze_at:
        lines.append(f"💤 Отложено до {fmt_dt(rem.snooze_at, now)}")
    return "\n".join(lines)


def ping_text(rem: Reminder, now: datetime, late_from: datetime | None = None) -> str:
    lines = [f"🔔 <b>{escape(rem.text)}</b>"]
    if late_from:
        lines.append(f"<i>должно было сработать {fmt_dt(late_from, now)}</i>")
    if rem.repeat != "none" and not rem.done:
        lines.append(f"🔁 Следующее: {fmt_dt(rem.at, now)}")
    return "\n".join(lines)


def fmt_left(delta: timedelta) -> str:
    minutes = max(round(delta.total_seconds() / 60), 1)
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return fmt_duration(days * 24 * 60) + (f" {hours} ч" if hours else "")
    if hours:
        return f"{hours} ч" + (f" {mins} мин" if mins else "")
    return f"{mins} мин"


def before_text(rem: Reminder, now: datetime) -> str:
    return f"⏰ Через {fmt_left(rem.at - now)}: <b>{escape(rem.text)}</b>\n📅 {fmt_dt(rem.at, now)}"


def picker_title(mode: str, text: str) -> str:
    text = escape(text)
    return {
        "new": f"📝 <b>{text}</b>",
        "edit": f"🕐 Новое время для <b>{text}</b>",
        "snooze": f"💤 Отложить <b>{text}</b>",
    }[mode]


# ---------- выбор даты и времени ----------

CALENDAR_HINT = ("Выбери дату или напиши, например: "
                 "<i>завтра 18:30</i>, <i>25.12 10:00</i>, <i>в пт в 9</i>, <i>через 2 ч</i>")


def calendar_kb(year: int, month: int, today: date) -> InlineKeyboardMarkup:
    cur = year * 12 + month - 1
    first = today.year * 12 + today.month - 1
    rows = [
        [btn(f"Через {fmt_duration(m)}", Pick(a="rel", v=m)) for m in (15, 60, 180)],
        [btn(label, Pick(a="day", v=(today + timedelta(days=n)).toordinal()))
         for n, label in ((0, "Сегодня"), (1, "Завтра"), (2, "Послезавтра"))],
        [
            btn("‹", Pick(a="month", v=cur - 1)) if cur > first else btn(" ", NOOP),
            btn(f"{MONTHS[month - 1]} {year}", NOOP),
            btn("›", Pick(a="month", v=cur + 1)),
        ],
        [btn(d, NOOP) for d in WD],
    ]
    for week in calendar.Calendar().monthdatescalendar(year, month):
        row = []
        for d in week:
            if d.month != month:
                row.append(btn(" ", NOOP))
            elif d < today:
                row.append(btn("·", NOOP))
            else:
                label = f"•{d.day}•" if d == today else str(d.day)
                row.append(btn(label, Pick(a="day", v=d.toordinal())))
        rows.append(row)
    rows.append([btn("✖ Отмена", Pick(a="cancel"))])
    return kb(rows)


def _time_ok(day: date, h: int, m: int, now: datetime) -> bool:
    return day != now.date() or (h, m) > (now.hour, now.minute)


def times_kb(day: date, now: datetime) -> InlineKeyboardMarkup:
    quick = [btn(f"{h:02}:{m:02}", Pick(a="time", v=h * 60 + m))
             for h, m in QUICK_TIMES if _time_ok(day, h, m, now)]
    return kb(chunk(quick, 4) + [
        [btn("🕐 Другое время…", Pick(a="hours"))],
        [btn("« Дата", Pick(a="back")), btn("✖ Отмена", Pick(a="cancel"))],
    ])


def hours_kb(day: date, now: datetime) -> InlineKeyboardMarkup:
    hours = [btn(f"{h:02}", Pick(a="hour", v=h)) for h in range(24) if _time_ok(day, h, 59, now)]
    return kb(chunk(hours, 6) + [[btn("« Назад", Pick(a="day", v=day.toordinal()))]])


def minutes_kb(day: date, hour: int, now: datetime) -> InlineKeyboardMarkup:
    minutes = [btn(f"{hour:02}:{m:02}", Pick(a="time", v=hour * 60 + m))
               for m in range(0, 60, 5) if _time_ok(day, hour, m, now)]
    return kb(chunk(minutes, 4) + [[btn("« Часы", Pick(a="hours"))]])


def times_title(day: date, now: datetime) -> str:
    return f"📅 {fmt_day(day, now.date())} — во сколько? Выбери или напиши, например <i>18:30</i>"


# ---------- карточка и меню ----------

def card_kb(rem: Reminder) -> InlineKeyboardMarkup:
    return kb([
        [btn("🕐 Время", CardCb(a="time", id=rem.id)),
         btn("🔁 Повтор", CardCb(a="repeat", id=rem.id)),
         btn("⏰ Заранее", CardCb(a="before", id=rem.id))],
        [btn("✏️ Текст", CardCb(a="text", id=rem.id)),
         btn("🗑 Удалить", CardCb(a="del", id=rem.id))],
        [btn("📋 Все напоминания", CardCb(a="list"))],
    ])


def repeat_kb(rem: Reminder) -> InlineKeyboardMarkup:
    rows = [[btn(("✅ " if key == rem.repeat else "") + label, CardCb(a="setrep", id=rem.id, v=i))]
            for i, (key, label) in enumerate(REPEATS.items())]
    rows.append([btn("« Назад", CardCb(a="open", id=rem.id))])
    return kb(rows)


def before_kb(rem: Reminder) -> InlineKeyboardMarkup:
    options = [btn(("✅ " if m in rem.before else "") + f"за {fmt_duration(m)}",
                   CardCb(a="tgl", id=rem.id, v=m)) for m in BEFORE_OPTIONS]
    return kb(chunk(options, 2) + [[btn("« Готово", CardCb(a="open", id=rem.id))]])


def ping_kb(rem: Reminder) -> InlineKeyboardMarkup:
    return kb([
        [btn(label, PingCb(id=rem.id, v=m)) for m, label in SNOOZE_OPTIONS],
        [btn("💤 Отложить до…", PingCb(id=rem.id, v=-1)), btn("✅ Готово", PingCb(id=rem.id, v=0))],
    ])


def list_view(items: list[Reminder], now: datetime) -> tuple[str, InlineKeyboardMarkup | None]:
    if not items:
        return "Напоминаний нет. Просто напиши, о чём напомнить.", None
    rows = []
    for rem in items[:50]:
        mark = "💤 " if rem.snooze_at else ("🔁 " if rem.repeat != "none" else "")
        label = f"{mark}{fmt_short(rem.sort_key(), now)} · {rem.text}"
        rows.append([btn(label[:60], CardCb(a="open", id=rem.id))])
    return f"📋 Напоминания ({len(items)}):", kb(rows)


def admin_view(owner_id: int, users: list[int], status: str = "") -> tuple[str, InlineKeyboardMarkup]:
    lines = ["<b>Управление доступом</b>", f"Владелец: <code>{owner_id}</code>"]
    if users:
        lines += ["", "Пользователи:", *(f"• <code>{user_id}</code>" for user_id in users)]
    if status:
        lines += ["", status]
    rows = [[btn("➕ Добавить пользователя", AdminCb(a="add"))]]
    rows += [[btn(f"Закрыть доступ для {user_id}", AdminCb(a="remove", id=user_id))] for user_id in users]
    return "\n".join(lines), kb(rows)
