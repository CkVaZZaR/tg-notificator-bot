# notification-bot

Личный Telegram-бот-напоминалка: дата и время, повторы, «заранее» (за день, за час…), отложить.
Напоминания хранятся в одном JSON-файле, бот работает одним процессом (long polling) под procd.

## 1. Telegram

1. [@BotFather](https://t.me/BotFather) → `/newbot` → сохрани токен (нужен **новый** бот, не токен tg-sticker:
   два процесса на одном токене будут отбирать друг у друга апдейты).
2. Свой числовой ID тот же, что в `config.env` у tg-sticker.

## 2. Копирование на роутер

С мака (в dropbear нет sftp, поэтому `scp -O`):

```sh
ssh root@192.168.1.1 'mkdir -p /opt/notification-bot'
scp -O bot.py config.py parse.py store.py ui.py requirements.txt config.env.example root@192.168.1.1:/opt/notification-bot/
scp -O deploy/notification-bot.init root@192.168.1.1:/etc/init.d/notification-bot
```

## 3. Установка на роутере

```sh
cd /opt/notification-bot
python3 -m venv venv
venv/bin/pip install -r requirements.txt

cp config.env.example config.env
vi config.env                   # BOT_TOKEN, OWNER_ID, при желании TIMEZONE и DEFAULT_BEFORE

# пробный запуск в консоли (Ctrl+C для выхода)
venv/bin/python bot.py
```

Если ругается на часовой пояс (в сборке Python нет `zoneinfo`), укажи сдвиг: `TIMEZONE=+03:00`.
Часовой пояс самого роутера роли не играет, но часы должны быть синхронизированы (NTP в OpenWrt включён по умолчанию).

Если в боте всё работает, ставим автозапуск:

```sh
chmod +x /etc/init.d/notification-bot
/etc/init.d/notification-bot enable
/etc/init.d/notification-bot start
logread -f -e notification-bot   # логи
```

## Использование

- Просто напиши текст, затем выбери дату в календаре и время кнопками (или напиши время текстом).
- Можно сразу с датой: `Позвонить маме завтра в 18:00`, `Оплатить свет 25.12 10:00`,
  `Духовка через 40 мин`, `пт 9:00 отчёт`, `Таблетки вечером`.
- Понимает: `18:30`, `завтра`, `послезавтра`, `пн`…`вс`, `в пятницу`, `25.12`, `25.12.2027`, `25 декабря`,
  `в 7 вечера`, `утром/днём/вечером`, `через 2 ч`, `через полчаса`, `через 3 дня в 10:00`.
- После создания приходит карточка: 🕐 время, 🔁 повтор (каждый день / по будням / неделя / месяц / год),
  ⏰ заранее (за 15 мин … за неделю, можно несколько), ✏️ текст, 🗑 удалить.
- Сработавшее напоминание можно отложить: +15 мин, +1 ч, +3 ч, завтра или до любого времени. «✅ Готово» убирает разовое.
- Если бот был выключен, пропущенные напоминания придут после запуска с пометкой «должно было сработать …».
- `/list` — все напоминания, `/new` — новое, `/cancel` — отменить ввод.

Данные: `$DATA_DIR/reminders.json`. Его можно скопировать как бэкап.

## Обновление

```sh
scp -O bot.py config.py parse.py store.py ui.py root@192.168.1.1:/opt/notification-bot/
ssh root@192.168.1.1 /etc/init.d/notification-bot restart
```
