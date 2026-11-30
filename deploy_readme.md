# Запуск TgAI локально (Windows / PowerShell)

> **Текущее состояние:** ядро MVP работает: сбор Lenta → `grouped_news`/`grouped_news_sources` → генерация по всем источникам → превью/согласование → публикация. Реализованы ссылки на источники и режим сна `/sleep`. DeepSeek-клиент проверен живыми запросами, но по умолчанию локально включены заглушки (`USE_STUBS=1`). Не реализованы Telegram-пресет, интеграция источника `news_tbd` и circuit breaker.

## 1. Открыть проект и активировать окружение

Все команды ниже выполняйте из корня проекта `E:\TgAI`:

```powershell
cd E:\TgAI
conda activate tgai
```

Если окружение ещё не создано:

```powershell
conda create -n tgai python=3.11
conda activate tgai
python -m pip install -r requirements.txt
```

Убедитесь, что используются Python и команды из conda-окружения:

```powershell
python -c "import sys; print(sys.executable)"
Get-Command alembic, arq
```

Пути должны указывать на `E:\Anaconda\envs\tgai`, а не на Anaconda `base`. В текущем окружении установлен Python 3.11.18. Это согласуется с `numpy==1.24.4` и `pandas==2.0.3` в `requirements.txt`; для Python 3.12 эти закреплённые версии слишком старые.

## 2. Подготовить конфигурацию

Если локального `.env` ещё нет, скопируйте шаблон:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Укажите настоящий `BOT_TOKEN`. Для локального запуска оставьте заглушки включёнными и проверьте DSN:

```dotenv
BOT_TOKEN=ваш_токен
PROXY_URL=
MYSQL_DSN=mysql+aiomysql://tgai:tgai@localhost:3306/tgai
REDIS_URL=redis://localhost:6379/0
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
USE_STUBS=1
OPERATOR_CHAT_ID=
```

`BOT_TOKEN` обязателен при загрузке `config.settings`, в том числе при запуске Alembic и DB-скриптов. Не коммитьте `.env` и не вставляйте секреты в `config.py`. `OPERATOR_CHAT_ID` (необязательно) — chat_id оператора: бот шлёт туда сообщение о запуске, а воркер — инциденты генерации и зависших публикаций. `USE_STUBS=0` включает `DeepSeekClient` и `GroupingSplitter`; для этого нужен `DEEPSEEK_API_KEY`.

### Переключение на DeepSeek

Для локальной разработки удобно оставить `USE_STUBS=1`: сбор работает, но группировка идёт через `DevSplit` (одна новость = одна группа), а текст поста — детерминированная заглушка `MockLLMClient`.

Для реальной группировки и генерации:

```dotenv
USE_STUBS=0
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_MODEL=deepseek-chat
```

После изменения `.env` перезапустите воркер: `DeepSeekClient` и `GroupingSplitter` создаются в `on_startup`. Бот LLM напрямую не использует. Сбор остаётся общим: `GroupingSplitter` наследует `collect` у `DevSplit`, меняется только `cluster`.

Проверка ключа и сети без запуска воркера:

```powershell
@'
import asyncio
from llm.deepseek import DeepSeekClient


async def main():
    reply = await DeepSeekClient().chat(
        [{"role": "user", "content": "Reply with one word: ok"}]
    )
    print(reply)


asyncio.run(main())
'@ | python -
```

Если команда печатает ответ, ключ и сеть в порядке. Для проверки JSON mode передайте `json_mode=True` и попросите вернуть JSON. Ошибка `402` означает недостаточно средств и не ретраится; `429`/5xx клиент повторяет до трёх раз с backoff. `DEEPSEEK_BASE_URL` можно заменить на совместимый gateway, если прямой доступ к `api.deepseek.com` недоступен.

## 3. Запустить инфраструктуру

Запустите Docker Desktop и дождитесь запуска Linux Engine. Затем выполните:

```powershell
docker compose up -d
docker compose ps
```

Дождитесь, пока MySQL и Redis будут healthy. MySQL нужен боту и воркеру; Redis используется ARQ-воркером и aiogram FSM.

## 4. Создать схему и начальные данные

Примените миграции и заполните источники, темы и маппинги рубрик:

```powershell
alembic upgrade head
python -m scripts.seed_data
```

Текущая голова миграций: `c3e5f7a9b1d2`.

`seed_data` идемпотентен: создаёт 3 источника, 13 тем (9 рубрик Lenta + «Все рубрики» + алиасы `security`/`economy`/`tech`), 10 маппингов `source_topic_rubrics` (Lenta `bloc` 0–9) и системные блоки `prompt_blocks` для стиля, персоны и эмоций. Старые кастомные `post_style_prompt`/`post_emotion_prompt` бэкфилятся в кастомные блоки. Новые топики и источники подключаются функциями `db.repos.create_topic` и `upsert_source_topic`.

Для проверки сбора воркером создайте тестового клиента, канал и подписки:

```powershell
python -m scripts.seed_test_channel
```

Сид можно запускать повторно; тестовый канал будет найден по `tg_channel_id`. По умолчанию тестовый клиент получает `tg_chat_id=1` и сразу помечается `is_bot_blocked=1`, чтобы не пытаться доставлять ему превью. Для живой проверки задайте реальные `TEST_TG_USER_ID` и `TEST_TG_CHAT_ID`.

## 5. Запустить бота

Запускайте модулем из корня проекта, не прямым путём к `bot/main.py`:

```powershell
python -m bot.main
```

При старте бот присылает «✅ TgAI запущен и готов к работе» оператору (`OPERATOR_CHAT_ID`) и владельцам каналов; одному чату — одно сообщение.

Откройте Telegram и отправьте боту `/start`: он покажет описание и полный список команд. Для подключения каждого публичного канала отдельно используйте `/connect`: добавьте бота администратором с правом публикации, отправьте `@username` канала или ссылку `https://t.me/username`, затем выберите темы, интервалы, режим и тихие часы. Подключённый канал сразу становится активным для вашей учётной записи; чтобы переключиться между каналами, используйте `/list`. Активный выбор хранится в `client_preferences.active_channel_id` отдельно для каждого пользователя.

## 6. Запустить воркер

Откройте второй PowerShell в `E:\TgAI` и активируйте то же окружение:

```powershell
conda activate tgai
```

Затем запустите воркер отдельной командой:

```powershell
arq worker.main.WorkerSettings
```

Воркер запускает сбор при старте и далее каждые 30 секунд; генератор каналов проверяется в секунды 15 и 45; TTL-очистка выполняется раз в час; восстановление зависших публикаций (`sending` старше 15 минут) — каждые 5 минут. На канал действует Redis-lock, чтобы цикл генерации не выполнялся параллельно. Тихие часы учитываются в генерации по часовому поясу владельца (`clients.timezone`). В manual-режиме за цикл создаётся до `generate_batch_size` черновиков (по умолчанию 5), в auto — всегда один; порядок выбора групп — FIFO. Минимальный интервал генерации — 120 секунд, максимальный — 86400 секунд (24 часа).

При `USE_STUBS=1` для сбора используется `DevSplit` с `LentaParser` (async, `type=1`, ретраи, пагинация) и fallback-схемой «одна новость — одна `grouped_news`». При создании группы источник копируется в `grouped_news_sources` (`title`, `body`, `url`).

При `USE_STUBS=0` используется `GroupingSplitter`: группировка по заголовку и `snippet` через DeepSeek, полная и инкрементальная. Для существующих групп передаются заголовки за 24 часа; новые источники добавляются в `grouped_news_sources`. Сбор при этом не меняется: `GroupingSplitter` наследует `collect` у `DevSplit`, отличие только в `cluster`.

Генерация использует настройки `/length`, `/style`, `/persona`, `/emotions` и `grouped_news` со всеми источниками: `topic`, `grouped_news.title`, `source_name`, `source_title`, полный `body` с лимитами 8 000/32 000 символов. System prompt собирается из базового промпта и блоков `prompt_blocks` (стиль + персона + эмоции + лимит длины); `drafts.generation_meta` хранит коды/версии блоков, модель и `max_chars`. В manual-режиме за цикл обрабатывается до `generate_batch_size` групп (по умолчанию 5), в auto — одна; группы выбираются FIFO. При `USE_STUBS=1` работает `MockLLMClient`, при `USE_STUBS=0` — DeepSeek. Публикация — отдельная ARQ-задача с кэшем `image_cache` (URL → `tg_file_id`).

### Режим сна и ссылки на источники

- `/sleep` выставляет `channel_settings.sleep_enabled=1`: генератор больше не создаёт черновики для канала, но collector продолжает собирать новости.
- Если у топика все active-каналы спят, группировка (`cluster`) пропускается; собранные новости остаются в `news_items` со `status='new'`.
- При выключении сна `/sleep` сбрасывает `job.next_run_at`, поэтому канал попадёт в ближайший цикл генератора (до 30 секунд).
- `show_source_links` включается в `/settings` кнопкой-переключателем `✅ Показывать` / `❌ Не показывать`; сохранение — кнопкой «Готово». Ссылки сохраняются в `drafts.source_links` на момент создания черновика; выключение настройки не удаляет ссылки из уже созданных черновиков. `/new_post` ссылок не получает.

### Команды и сценарии в Telegram

- `/start` — описание бота и список команд.
- `/connect` — подключить публичный канал, затем настроить темы, интервалы, размер пакета драфтов, режим и тихие часы. У бота должны быть права администратора и публикации.
- `/list` — показать доступные каналы, роли и выбрать активный канал. Активный выбор хранится отдельно для каждого пользователя в `client_preferences.active_channel_id`.
- `/settings` — изменить настройки активного канала (владелец).
- `/length` — длина поста: короткий (<400), средний (<800), длинный (<1600) или свой размер (владелец).
- `/style` — оформление: системные блоки, свой блок или предпросмотр system prompt (владелец). Для custom-блока показывает его текст цитатой.
- `/persona` — стиль речи: системные блоки, свой блок или предпросмотр system prompt (владелец). Для custom-блока показывает его текст цитатой.
- `/emotions` — эмоциональный тон: системные блоки, свой блок или предпросмотр system prompt (владелец). Для custom-блока показывает его текст цитатой.
- `/status` — состояние канала, размер очереди на генерацию, следующий запуск и время последнего сбора/группировки.
- `/new_post` — создать ручной черновик для согласования.
- `/notifications` — посмотреть и переключить личные уведомления о согласованиях и публикациях.
- `/invite` — создать одноразовую ссылку для администратора (владелец). Приглашённый открывает ссылку и запускает `/start`.
- `/members` — список участников активного канала (владелец).
- `/kick` — удалить администратора из активного канала (владелец).
- `/sleep` — включить/выключить режим сна канала.
- `/unlink` — выбрать канал: владелец отключает его, администратор выходит. Для публичного канала нужно подтвердить действие отправкой username (`@name`) или публичной ссылки `t.me`.

В `/settings` интервал генерации выбирается из пресетов 2, 5, 15 и 30 минут или задаётся вручную в минутах (до 24 часов). Если выбран свой интервал, он показывается в меню цитатой. После интервала выбирается размер пакета черновиков (1–5, только для manual; в auto всегда 1), затем режим и тихие часы. Тихие часы можно выключить, выбрать 23:00–08:00, 00:00–07:00 или задать свой диапазон `ЧЧ:ММ–ЧЧ:ММ`; свой диапазон показывается цитатой. В конце — кнопка-переключатель `show_source_links` (`✅ Показывать` / `❌ Не показывать`); сохранение — кнопкой «Готово». В меню настроек и контента есть кнопка `✖️ Выход`: она закрывает текущее меню и сбрасывает незавершённый сценарий. Если ссылки включены, внизу поста и в превью появляется ссылка на источник: один — кликабельный, несколько — первый источник + `и ещё N`; сырой URL и `— URL` не выводятся. Автоматический link preview Telegram отключён и для постов, и для превью: ссылка остаётся кликабельной, карточка источника не появляется. Настройка применяется к новым черновикам; `drafts.source_links` хранит снимок источников.

`/unlink` владельца не удаляет историю: канал помечается `removed`, участники отключаются, незавершённые черновики становятся `expired`, режим сна сбрасывается. Повторное `/connect` реактивирует канал.

Роль хранится отдельно для каждого членства (`channel_members.role`): `owner` управляет настройками и участниками, `admin` создаёт и согласует черновики. Владелец создаёт одноразовую ссылку командой `/invite`; приглашённый открывает её и нажимает `/start`, после чего получает роль `admin`. Команды управления каналом применяются к активному каналу пользователя.

В режиме `manual` участники с `notify_approvals=1` получают превью с кнопками Approve/Reject/Edit. У ручных черновиков есть кнопка «Подогнать под стилизацию (ИИ)»: текст добавляется в `grouped_news` и сразу прогоняется через генератор, результат возвращается в тот же черновик. Для реальной стилизации нужен `USE_STUBS=0`; при `USE_STUBS=1` вернётся заглушка. После Approve или Reject превью удаляется из чатов. В режиме `auto` пост после генерации ставится в очередь публикации. После публикации ручного поста уведомление всегда получает его автор, а также участники с `notify_publications=1`; для `generated`-постов уведомляются только участники с этим флагом. `/notifications` показывает и переключает оба личных флага текущего участника (команда доступна ролям `owner` и `admin`). Значения хранятся в `channel_members`; `channel_settings.notify_publications` задаёт только дефолт для новых участников.

Лимит ожидающих черновиков задаётся настройкой канала (по умолчанию 50) и является общим: учитываются все черновики всех авторов и администраторов этого канала.

Контент-настройки (`post_length`, `post_style`, `post_emotion` и кастомные промпты) применяются только к активному каналу. В `/style` доступны системные пресеты «Новостной», «Выжимка», «Смешанный» и «Детская передача». Стандартные пресеты удалить нельзя; кнопка «Удалить свой …» появляется только при сохранённом кастомном значении и сбрасывает его на дефолт (`medium`/`news`/`neutral`).

Чтобы проверить один цикл сбора без ARQ:

```powershell
python -m scripts.collect_once russia
```

Скрипт выбирает реализацию по `USE_STUBS`: при `1` — `DevSplit` (одна новость — одна группа), при `0` — `GroupingSplitter` с DeepSeek. В обоих случаях создаются `grouped_news` и `grouped_news_sources`, а `news_items.status` становится `grouped`.

Если вывод `collected = 0`, сначала проверьте, что справочники заполнены и что новые новости ещё не лежат в БД:

```sql
SELECT COUNT(*) FROM source_topic_rubrics;
SELECT status, COUNT(*) FROM news_items GROUP BY status;
```

Все уже собранные новости имеют `status='grouped'`; повторный запуск не создаёт дублей и может вернуть `0/0`. Для проверки на чистой БД используйте отдельную тестовую базу или новый топик/источник.

## Проверка после запуска

1. `/start` → `/connect` → выбрать темы, интервалы (2/5/15/30 минут или свой до 24 часов), размер пакета драфтов (для manual), режим и тихие часы (пресет или свой диапазон).
2. `/settings` → дойти до переключателя ссылок → включить `✅ Показывать` и нажать «Готово». `/status` должен показать `Ссылки на источники: ✅` и `Режим сна: выключен`.
3. `/sleep` → `/status` показывает сон; повторный `/sleep` выключает его и возвращает генерацию.
4. Дождаться нового черновика в manual-режиме: внизу превью должна быть строка `Источник: ...` (в превью — текстом, с URL). В опубликованном посте один источник — кликабельная ссылка, несколько — первый источник + `и ещё N`.
5. Нажать Approve и проверить публикацию: превью должно исчезнуть из чата, ссылка должна быть кликабельной, текст не должен превышать лимит 1024 символа для фото и 4096 для текста. Для ручного черновика проверить кнопку «Подогнать под стилизацию (ИИ)»: должен появиться обновлённый черновик с учётом style/persona/emotion.
6. Проверить БД:

```sql
SELECT channel_id, show_source_links, sleep_enabled
FROM channel_settings;

SELECT id, grouped_news_id, text, source_links
FROM drafts
ORDER BY id DESC
LIMIT 5;
```

`drafts.source_links` — снимок на момент создания черновика. Если потом выключить `show_source_links`, ссылки в уже созданных черновиках останутся.

Для чистого прогона сбора без ожидания cron используйте отдельную БД `tgai_demo`:

```powershell
docker exec tgai-mysql mysql -uroot -proot -e "CREATE DATABASE IF NOT EXISTS tgai_demo CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci; GRANT ALL ON tgai_demo.* TO 'tgai'@'%'; FLUSH PRIVILEGES;"
$env:MYSQL_DSN="mysql+aiomysql://tgai:tgai@localhost:3306/tgai_demo"
alembic upgrade head
python -m scripts.seed_data
python -m scripts.collect_once russia
```

## Остановка

Остановите процессы бота и воркера сочетанием `Ctrl+C`. Контейнеры остановите так:

```powershell
docker compose down
```

Named volumes не удаляются этой командой, поэтому данные MySQL сохраняются.

## Примечания

- `python -m scripts.dump_fixture` делает реальный запрос к Lenta.ru и записывает ответ в `tests/fixtures/lenta.json`.
- `python -m scripts.smoke_db` записывает тестовые строки в БД.
- Для DB-команд и миграций также требуется корректный `.env`, поскольку они импортируют `config.settings`.
- `parsers/legacy_LentaRu.py` — исходный legacy-парсер, `parsers/fallback_lenta_legacy.py` — fallback; в работе используется `parsers/lenta.py`.
- `news_items.body` — полный текст новости, `news_items.snippet` — короткий лид до 1000 символов.

## Тесты

Тесты работают только с тестовой БД: `tests/conftest.py` завершает запуск с
`REFUSE: не тестовая БД`, если имя БД в `MYSQL_DSN` не заканчивается на `_test`.

```powershell
docker exec tgai-mysql mysql -uroot -proot -e "CREATE DATABASE IF NOT EXISTS tgai_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci; GRANT ALL ON tgai_test.* TO 'tgai'@'%'; FLUSH PRIVILEGES;"
$env:MYSQL_DSN="mysql+aiomysql://tgai:tgai@localhost:3306/tgai_test"
alembic upgrade head
python -m pytest tests -q
```

Для тестов нужны `pytest` и `pytest-asyncio` (в `requirements.txt` их нет):

```powershell
python -m pip install pytest pytest-asyncio
```

Тесты не ходят в реальный Telegram/Lenta/DeepSeek: сеть и бот замоканы (`AsyncMock`). Последний полный прогон — **195 passed**.

Дополнительные проверки:

```powershell
conda run -n tgai ruff check bot db worker gen llm split tests scripts
conda run -n tgai python -m compileall -q bot db worker gen llm split tests scripts
```

`ruff` не входит в `requirements.txt`; при необходимости установите его отдельно: `python -m pip install ruff`.

## Управление MySQL и проверка данных

Команды выполняются из корня проекта.

### Состояние и управление контейнером

```powershell
# Запустить только MySQL
docker compose up -d mysql

# Проверить состояние
docker compose ps mysql

# Посмотреть логи (Ctrl+C — выйти из просмотра)
docker compose logs -f mysql

# Перезапустить, остановить или снова запустить MySQL
docker compose restart mysql
docker compose stop mysql
docker compose start mysql
```

### Подключиться к MySQL

```powershell
docker exec -it tgai-mysql mysql -utgai -p tgai
```

На запрос `Enter password:` введи `tgai`. При вводе символы и звёздочки **не отображаются** — набери пароль вслепую и нажми Enter.

В консоли MySQL можно проверить подключение и таблицы:

```sql
SELECT VERSION();
SHOW TABLES;
```

Проверить новую схему новостей:

```sql
SHOW TABLES LIKE 'grouped%';
SHOW COLUMNS FROM grouped_news;
SHOW COLUMNS FROM grouped_news_sources;
SHOW COLUMNS FROM news_items LIKE 'body';
SHOW COLUMNS FROM news_items LIKE 'snippet';
SHOW COLUMNS FROM drafts LIKE 'source_links';
SHOW COLUMNS FROM drafts LIKE 'generation_meta';
SHOW COLUMNS FROM channel_settings LIKE 'show_source_links';
SHOW COLUMNS FROM channel_settings LIKE '%block_id';
SHOW TABLES LIKE 'prompt_blocks';
SHOW COLUMNS FROM prompt_blocks;
SHOW COLUMNS FROM topics LIKE 'last_grouped_at';
```

Проверить последние новости и группы:

```sql
SELECT id, title, status, grouped_news_id
FROM news_items
ORDER BY id DESC
LIMIT 10;

SELECT id, topic_id, title, status, created_at
FROM grouped_news
ORDER BY id DESC
LIMIT 10;

SELECT grouped_news_id, source_name, title, CHAR_LENGTH(body) AS body_len, url
FROM grouped_news_sources
ORDER BY id DESC
LIMIT 10;
```

Проверить последние регистрации через `/start`:

```sql
SELECT id, tg_user_id, tg_chat_id, username, first_name, created_at, updated_at
FROM clients
ORDER BY updated_at DESC
LIMIT 10;
```

Найти конкретного пользователя по Telegram ID:

```sql
SELECT id, tg_user_id, tg_chat_id, username, first_name
FROM clients
WHERE tg_user_id = 123456789; -- замените на свой Telegram ID
```

Выйти из MySQL:

```sql
exit
```

Для разового запроса без интерактивного ввода можно использовать команду ниже. Она передаёт локальный пароль в аргументах процесса и подходит только для dev-конфигурации:

```powershell
docker exec tgai-mysql mysql -utgai -ptgai tgai -e "SELECT id, title, status, grouped_news_id FROM news_items ORDER BY id DESC LIMIT 10;"
```

## Диагностика типовых ошибок

- `TelegramConflictError: terminated by other getUpdates request` — запущено несколько экземпляров бота. Оставьте один процесс:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'bot.main' } |
  Select-Object ProcessId, CommandLine
```

- `Bad Request: chat not found` — у клиента неверный `tg_chat_id`. `scripts.seed_test_channel` создаёт тестового клиента с `tg_chat_id=1` и помечает его `is_bot_blocked=1`; при первом неудачном startup-уведомлении старый такой клиент тоже блокируется автоматически. Для живой проверки подключайте реальный канал через `/connect`, а не тестовый сид.
- `cron:tick_collector max retries 1 exceeded` — ARQ нашёл прерванный запуск прошлого воркера. Обычно сообщение одноразовое и черновики не удаляет. Если повторяется, остановите воркер и удалите только `arq:in-progress:*` (не `arq:queue`), затем запустите снова.

## Что ещё не реализовано

- Telegram-пресет и интеграция источника `news_tbd`.
- Circuit breaker и расширенная обработка инцидентов DeepSeek.
- Production-hardening: CI/CD, контейнеризация бота и воркера, метрики/трейсинг, нагрузочные тесты.

## Ограничения текущего состояния

- `USE_STUBS=1` по умолчанию: `DevSplit` (одна новость = одна `grouped_news`) и `MockLLMClient`; для реальной группировки и генерации нужны `USE_STUBS=0` и `DEEPSEEK_API_KEY`.
- Источник новостей пока один — Lenta. Топик `forces` скрыт из picker'а: в Lenta `bloc` 1–9 нет подходящей рубрики.
- В тестах внешние вызовы замоканы; живые проверки Telegram и DeepSeek выполняются вручную.
- Бот и воркер запускаются локально; в Docker подняты только MySQL и Redis.
