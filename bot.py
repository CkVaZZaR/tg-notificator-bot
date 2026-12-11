"""Личный бот-напоминалка: дата/время, повторы, «заранее», отложить."""

import asyncio
import logging
from datetime import date, datetime, time, timedelta

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BotCommand, CallbackQuery, InlineKeyboardMarkup, Message

import ui
from config import load_config
from parse import parse, resolve, split_text
from store import Store, next_occurrence
from ui import CardCb, Pick, PingCb

log = logging.getLogger("notification-bot")

HELP = (
    "Напиши, о чём напомнить, — дальше выберешь дату и время кнопками.\n"
    "Можно сразу с датой: <i>Позвонить маме завтра в 18:00</i>, <i>Оплатить свет 25.12 10:00</i>, "
    "<i>Выключить духовку через 40 мин</i>, <i>пт 9:00 отчёт</i>.\n\n"
    "В карточке напоминания настраиваются повтор, «заранее» (за день, за час…) и текст. "
    "Когда напоминание приходит, его можно отложить.\n\n"
    "/list — все напоминания\n"
    "/new — новое напоминание\n"
    "/cancel — отменить ввод"
)
LATE_AFTER = timedelta(minutes=2)
PURGE_AFTER = timedelta(days=2)

cfg = load_config()
bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode="HTML"))
store = Store(cfg.data_dir / "reminders.json", cfg.tz, cfg.default_before)
wake = asyncio.Event()  # будит планировщик после изменений


def now_tz() -> datetime:
    return datetime.now(cfg.tz)


def changed() -> None:
    store.save()
    wake.set()


async def show(text: str, markup: InlineKeyboardMarkup | None = None, mid: int | None = None) -> int:
    """Редактирует сообщение mid, а если не вышло — шлёт новое. Возвращает id сообщения."""
    if mid:
        try:
            await bot.edit_message_text(text=text, chat_id=cfg.owner_id, message_id=mid, reply_markup=markup)
            return mid
        except TelegramBadRequest as e:
            if "not modified" in e.message:
                return mid
            log.info("Не смог отредактировать %s: %s", mid, e.message)
    msg = await bot.send_message(cfg.owner_id, text, reply_markup=markup)
    return msg.message_id


class Wizard(StatesGroup):
    text = State()  # ждём текст напоминания после /new
    when = State()  # открыт выбор даты/времени (mode: new / edit / snooze)
    rename = State()  # ждём новый текст


router = Router()
# Бот только для владельца, остальных молча игнорируем
router.message.filter(F.from_user.id == cfg.owner_id)
router.callback_query.filter(F.from_user.id == cfg.owner_id)

strangers = Router()


@strangers.message()
@strangers.callback_query()
async def on_stranger(event: Message | CallbackQuery) -> None:
    user = event.from_user
    log.warning("Игнорирую апдейт от id=%s (@%s)", user.id if user else None, user.username if user else None)


# ---------- команды ----------

@router.message(CommandStart())
@router.message(Command("help"))
async def on_help(message: Message) -> None:
    await message.answer(HELP)


@router.message(Command("new"))
async def on_new(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(Wizard.text)
    await message.answer("О чём напомнить?")


@router.message(Command("list"))
async def on_list(message: Message, state: FSMContext) -> None:
    text, markup = ui.list_view(store.visible(), now_tz())
    await message.answer(text, reply_markup=markup)


@router.message(Command("cancel"))
async def on_cancel(message: Message, state: FSMContext) -> None:
    if await state.get_state() == Wizard.when.state:
        await close_picker(state)
    await state.clear()
    await message.answer("Ок, отменил")


@router.message(F.text.startswith("/"))
async def on_unknown_command(message: Message) -> None:
    await message.answer(HELP)


# ---------- выбор даты/времени ----------

async def open_picker(state: FSMContext, mode: str, title_text: str, *,
                      rid: int = 0, day: date | None = None, mid: int | None = None) -> None:
    """Показывает календарь (или сразу выбор времени, если день известен)."""
    now = now_tz()
    title = ui.picker_title(mode, title_text)
    if day:
        mid = await show(f"{title}\n\n{ui.times_title(day, now)}", ui.times_kb(day, now), mid)
    else:
        mid = await show(f"{title}\n\n{ui.CALENDAR_HINT}", ui.calendar_kb(now.year, now.month, now.date()), mid)
    await state.set_state(Wizard.when)
    await state.set_data({"mode": mode, "text": title_text, "rid": rid,
                          "day": day.isoformat() if day else None, "msg": mid})


async def apply_when(state: FSMContext, dt: datetime) -> None:
    data = await state.get_data()
    mode, mid = data["mode"], data["msg"]
    now = now_tz()
    await state.clear()
    if mode == "new":
        rem = store.add(data["text"], dt, now)
        changed()
        await show(ui.card_text(rem, now, "✅ Напомню"), ui.card_kb(rem), mid)
        return
    rem = store.get(data["rid"])
    if rem is None:
        await show("Это напоминание уже удалено", mid=mid)
        return
    if mode == "edit":
        store.reschedule(rem, dt, now)
        changed()
        await show(ui.card_text(rem, now), ui.card_kb(rem), mid)
    else:  # snooze
        rem.snooze_at = dt
        changed()
        await show(f"🔔 <b>{ui.escape(rem.text)}</b>\n💤 Отложено до {ui.fmt_dt(dt, now)}", mid=mid)


async def close_picker(state: FSMContext) -> None:
    """Отмена: возвращаем сообщение в состояние до открытия выбора."""
    data = await state.get_data()
    mode, mid = data.get("mode"), data.get("msg")
    await state.clear()
    rem = store.get(data.get("rid", 0))
    if mode == "edit" and rem:
        await show(ui.card_text(rem, now_tz()), ui.card_kb(rem), mid)
    elif mode == "snooze" and rem:
        await show(ui.ping_text(rem, now_tz()), ui.ping_kb(rem), mid)
    else:
        await show("❌ Отменено", mid=mid)


@router.callback_query(Pick.filter())
async def on_pick(query: CallbackQuery, callback_data: Pick, state: FSMContext) -> None:
    a, v = callback_data.a, callback_data.v
    if a == "noop":
        await query.answer()
        return
    data = await state.get_data()
    mid = query.message.message_id if query.message else None
    if await state.get_state() != Wizard.when.state or data.get("msg") != mid:
        await query.answer("Это меню устарело", show_alert=True)
        return

    now = now_tz()
    title = ui.picker_title(data["mode"], data["text"])
    day = date.fromisoformat(data["day"]) if data.get("day") else None

    if a in ("rel", "time"):
        if a == "rel":
            dt = (now + timedelta(minutes=v)).replace(second=0, microsecond=0)
        else:
            dt = datetime.combine(day, time(v // 60, v % 60), tzinfo=cfg.tz)
        if dt <= now:
            await query.answer("Это время уже прошло", show_alert=True)
            return
        await apply_when(state, dt)
    elif a in ("month", "back"):
        y, m = divmod(v, 12) if a == "month" else ((day or now).year, (day or now).month - 1)
        await show(f"{title}\n\n{ui.CALENDAR_HINT}", ui.calendar_kb(y, m + 1, now.date()), mid)
    elif a == "day":
        day = date.fromordinal(v)
        await state.update_data(day=day.isoformat())
        await show(f"{title}\n\n{ui.times_title(day, now)}", ui.times_kb(day, now), mid)
    elif a == "hours":
        await show(f"{title}\n\n📅 {ui.fmt_day(day, now.date())} — какой час?", ui.hours_kb(day, now), mid)
    elif a == "hour":
        await show(f"{title}\n\n📅 {ui.fmt_day(day, now.date())}, {v:02}:__ — минуты?",
                   ui.minutes_kb(day, v, now), mid)
    elif a == "cancel":
        await close_picker(state)
    await query.answer()


@router.message(Wizard.when, F.text)
async def on_when_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    now = now_tz()
    base_day = date.fromisoformat(data["day"]) if data.get("day") else None
    w = parse(message.text, now.date())
    if w is None:
        await message.reply("Не понял дату. Примеры: <i>18:30</i>, <i>завтра 9:00</i>, <i>25.12 10:00</i>, "
                            "<i>через 2 ч</i>. Или /cancel")
        return
    dt, day = resolve(w, now, base_day)
    if dt is None:  # только день — спрашиваем время
        await state.update_data(day=day.isoformat())
        title = ui.picker_title(data["mode"], data["text"])
        await show(f"{title}\n\n{ui.times_title(day, now)}", ui.times_kb(day, now), data["msg"])
    elif dt <= now:
        await message.reply("Это время уже прошло")
    else:
        await apply_when(state, dt)


# ---------- новое напоминание ----------

async def begin(message: Message, state: FSMContext, raw: str) -> None:
    now = now_tz()
    text, w = split_text(raw, now.date())
    dt, day = resolve(w, now) if w else (None, None)
    if dt and dt <= now:
        dt = day = None
    if day and day < now.date():
        day = None
    if dt:
        await state.clear()
        rem = store.add(text, dt, now)
        changed()
        await message.answer(ui.card_text(rem, now, "✅ Напомню"), reply_markup=ui.card_kb(rem))
    else:
        await open_picker(state, "new", text, day=day)


@router.message(Wizard.text, F.text)
async def on_new_text(message: Message, state: FSMContext) -> None:
    await begin(message, state, message.text)


@router.message(Wizard.rename, F.text)
async def on_rename(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    rem = store.get(data["rid"])
    if rem is None:
        await message.answer("Это напоминание уже удалено")
        return
    rem.text = message.text.strip()
    changed()
    await show(ui.card_text(rem, now_tz()), ui.card_kb(rem), data["msg"])


@router.message(StateFilter(None), F.text)
async def on_text(message: Message, state: FSMContext) -> None:
    await begin(message, state, message.text)


@router.message()
async def on_other(message: Message) -> None:
    await message.answer("Пришли текст напоминания. /help — подсказка")


# ---------- карточка ----------

@router.callback_query(CardCb.filter())
async def on_card(query: CallbackQuery, callback_data: CardCb, state: FSMContext) -> None:
    a, v = callback_data.a, callback_data.v
    mid = query.message.message_id if query.message else None
    now = now_tz()
    await state.clear()

    if a == "list":
        await show(*ui.list_view(store.visible(), now), mid=mid)
        await query.answer()
        return
    rem = store.get(callback_data.id)
    if rem is None:
        await query.answer("Это напоминание уже удалено", show_alert=True)
        await show(*ui.list_view(store.visible(), now), mid=mid)
        return

    if a == "open":
        await show(ui.card_text(rem, now), ui.card_kb(rem), mid)
    elif a == "time":
        await open_picker(state, "edit", rem.text, rid=rem.id, mid=mid)
    elif a == "repeat":
        await show(ui.card_text(rem, now) + "\n\nКак повторять?", ui.repeat_kb(rem), mid)
    elif a == "setrep":
        rem.repeat = ui.REPEAT_KEYS[v]
        rem.anchor_day = rem.at.day
        if rem.done and rem.repeat != "none":  # разовое уже сработало — запускаем серию дальше
            store.reschedule(rem, next_occurrence(rem, now, cfg.tz), now)
        changed()
        await show(ui.card_text(rem, now), ui.card_kb(rem), mid)
    elif a == "before":
        await show(ui.card_text(rem, now) + "\n\nКогда напомнить заранее?", ui.before_kb(rem), mid)
    elif a == "tgl":
        before = set(rem.before) ^ {v}
        store.set_before(rem, list(before), now)
        changed()
        await show(ui.card_text(rem, now) + "\n\nКогда напомнить заранее?", ui.before_kb(rem), mid)
    elif a == "text":
        await state.set_state(Wizard.rename)
        await state.set_data({"rid": rem.id, "msg": mid})
        await show(ui.card_text(rem, now) + "\n\n✏️ Пришли новый текст",
                   ui.kb([[ui.btn("« Отмена", CardCb(a="open", id=rem.id))]]), mid)
    elif a == "del":
        store.delete(rem.id)
        changed()
        await show(f"🗑 Удалено: <s>{ui.escape(rem.text)}</s>",
                   ui.kb([[ui.btn("📋 Все напоминания", CardCb(a="list"))]]), mid)
    await query.answer()


# ---------- сработавшее напоминание ----------

@router.callback_query(PingCb.filter())
async def on_ping(query: CallbackQuery, callback_data: PingCb, state: FSMContext) -> None:
    v = callback_data.v
    mid = query.message.message_id if query.message else None
    now = now_tz()
    rem = store.get(callback_data.id)
    if rem is None:
        await query.answer("Это напоминание уже удалено", show_alert=True)
        if isinstance(query.message, Message):  # убираем кнопки, текст оставляем
            await show(query.message.html_text, mid=mid)
        return

    if v > 0:
        rem.snooze_at = (now + timedelta(minutes=v)).replace(second=0, microsecond=0)
        changed()
        await show(f"🔔 <b>{ui.escape(rem.text)}</b>\n💤 Отложено до {ui.fmt_dt(rem.snooze_at, now)}", mid=mid)
    elif v == 0:
        rem.snooze_at = None
        if rem.done:  # разовое отработало — больше не нужно
            store.delete(rem.id)
        changed()
        await show(f"✅ <s>{ui.escape(rem.text)}</s>", mid=mid)
    else:
        await open_picker(state, "snooze", rem.text, rid=rem.id, mid=mid)
    await query.answer()


# ---------- планировщик ----------

async def tick(now: datetime) -> bool:
    """Отправляет всё, что пора. Возвращает False, если Telegram недоступен."""
    dirty = False
    try:
        for rem in list(store.items.values()):
            if rem.snooze_at and rem.snooze_at <= now:
                await bot.send_message(cfg.owner_id, ui.ping_text(rem, now), reply_markup=ui.ping_kb(rem))
                rem.snooze_at = None
                if rem.done:
                    rem.done_at = now  # чтобы не удалить сразу, пока кнопки ещё нужны
                dirty = True
            if rem.done:
                if not rem.snooze_at and now - rem.done_at > PURGE_AFTER:
                    store.delete(rem.id)
                    dirty = True
                continue
            if rem.at <= now:
                late_from = rem.at if now - rem.at > LATE_AFTER else None
                before = (rem.at, rem.sent_before, rem.done_at)
                store.fired(rem, now)  # сначала двигаем, чтобы в тексте было «следующее: …»
                try:
                    await bot.send_message(cfg.owner_id, ui.ping_text(rem, now, late_from),
                                           reply_markup=ui.ping_kb(rem))
                except Exception:
                    rem.at, rem.sent_before, rem.done_at = before  # не отправилось — повторим
                    raise
                dirty = True
                continue
            due = [m for m in rem.before if m not in rem.sent_before and rem.at - timedelta(minutes=m) <= now]
            if due:  # если подошло сразу несколько (бот был выключен) — одно сообщение
                await bot.send_message(cfg.owner_id, ui.before_text(rem, now))
                rem.sent_before += due
                dirty = True
        return True
    except Exception:
        log.exception("Не удалось отправить напоминание, повторю позже")
        return False
    finally:
        if dirty:
            store.save()


async def scheduler() -> None:
    while True:
        now = now_tz()
        ok = await tick(now)
        nearest = min((t for r in store.items.values() if (t := r.next_event())), default=None)
        timeout = 60.0  # не дольше минуты: на случай, если часы роутера прыгнули после NTP
        if nearest:
            timeout = min(timeout, max((nearest - now_tz()).total_seconds(), 0.5))
        if not ok:
            timeout = 15.0
        wake.clear()
        try:
            await asyncio.wait_for(wake.wait(), timeout)
        except asyncio.TimeoutError:
            pass


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    store.load()
    me = await bot.get_me()
    await bot.set_my_commands([
        BotCommand(command="list", description="Все напоминания"),
        BotCommand(command="new", description="Новое напоминание"),
        BotCommand(command="cancel", description="Отменить ввод"),
        BotCommand(command="help", description="Подсказка"),
    ])

    dp = Dispatcher()
    dp.include_routers(router, strangers)
    task = asyncio.create_task(scheduler())
    log.info("Запущен как @%s, напоминаний: %d, пояс: %s", me.username, len(store.items), cfg.tz)
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
