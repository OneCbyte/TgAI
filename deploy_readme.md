# Запуск NewsShifter локально (Windows / PowerShell)

> **Текущее состояние:** production-поток собирает новости Lenta.ru, РБК и Telegram-источников в глобальный пул, группирует события, роутит кастомные темы через DeepSeek, создаёт черновики для каналов и публикует их вручную после согласования или автоматически. Bot, ARQ Worker, MySQL и Redis контейнеризованы через `docker-compose.prod.yml`; Telegram-сбор работает внутри Worker. Пока весь стек запускается на ПК, перенос на VPS отложен. Флага `USE_STUBS` в runtime нет. Не реализованы парсер `t.me/s`, источник `news_tbd` и DeepSeek circuit breaker.
>
> Канонические PlantUML-диаграммы — [`uml_diagrams/README.md`](uml_diagrams/README.md): обзорная ERD на 31 таблицу, пять доменных ERD, C4 и sequence. Mermaid-дубли и старые схемы — в `uml_diagrams/_archive/`.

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

Укажите настоящий `BOT_TOKEN` и DeepSeek-ключи для локального запуска:

```dotenv
BOT_TOKEN=ваш_токен
PROXY_URL=
MYSQL_DSN=mysql+aiomysql://tgai:tgai@localhost:3306/tgai
REDIS_URL=redis://localhost:6379/0
DEEPSEEK_GROUPER_API_KEY=
DEEPSEEK_GENERATOR_API_KEY=
OPERATOR_CHAT_ID=
```

`BOT_TOKEN` обязателен при загрузке `config.settings`, в том числе при запуске Alembic и DB-скриптов. Не коммитьте `.env` и не вставляйте секреты в `config.py`. `OPERATOR_CHAT_ID` (необязательно) — chat_id оператора: бот шлёт туда сообщение о запуске, а воркер — инциденты генерации и зависших публикаций. Production Worker использует реальные DeepSeek-клиенты. Можно задать отдельные grouper/generator ключи, base URL и model; если role-specific ключи пусты, используется общий legacy `DEEPSEEK_API_KEY`.

### Ключи DeepSeek

Worker в текущем production-пути использует DeepSeek и для группировки, и для генерации. Рекомендуется задавать отдельные ключи и модели:

```dotenv
DEEPSEEK_GROUPER_API_KEY=...
DEEPSEEK_GROUPER_BASE_URL=https://api.deepseek.com
DEEPSEEK_GROUPER_MODEL=deepseek-chat
DEEPSEEK_GENERATOR_API_KEY=...
DEEPSEEK_GENERATOR_BASE_URL=https://api.deepseek.com
DEEPSEEK_GENERATOR_MODEL=deepseek-chat
```

Если role-specific ключи не заданы, клиент может использовать общий legacy `DEEPSEEK_API_KEY` и параметры `DEEPSEEK_BASE_URL`/`DEEPSEEK_MODEL`. После изменения `.env` перезапустите Worker: клиенты создаются при его запуске. Ручная стилизация запускается процессом бота и также требует generator key. `MockLLMClient` используется только в тестах; runtime-флага `USE_STUBS` нет.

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

## 3. Запустить dev-инфраструктуру

Этот режим поднимает только MySQL и Redis в Docker; bot и worker запускаются из conda. Запустите Docker Desktop и дождитесь запуска Linux Engine. Затем выполните:

```powershell
docker compose up -d
docker compose ps
```

Дождитесь, пока MySQL и Redis будут healthy. MySQL нужен боту и воркеру; Redis используется ARQ-воркером и aiogram FSM.

### Альтернативный режим: Production Compose на ПК

Это альтернативный путь вместо dev-шагов 4–6 ниже: `docker-compose.prod.yml` запускает отдельный production-проект `tgai-prod` со всеми четырьмя сервисами. MySQL/Redis не публикуются наружу; для локальной работы DBeaver включайте `docker-compose.prod.local.yml` и указывайте `127.0.0.1:3307`. Не запускайте dev и prod-процессы одновременно с одним bot token.

Соберите образ и запустите стек с миграцией/seed:

```powershell
docker build -t tgai:latest .
docker compose -f docker-compose.prod.yml up -d mysql redis
docker compose -f docker-compose.prod.yml --profile tools run --rm migrate
docker compose -f docker-compose.prod.yml up -d bot worker
docker compose -f docker-compose.prod.yml ps
```

Worker монтирует `./session_data:/app/session_data:rw`. Положите авторизованную Telethon-сессию в `session_data/parser_session.session`, задайте `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` и `TELEGRAM_SESSION_PATH=session_data/parser_session`. Проверка живой сессии:

```powershell
python -m scripts.smoke_telegram --channels durov,telegram --limit 3
```

Для DBeaver локально добавьте override ко всем командам Compose, меняющим сервисы:

```powershell
docker compose -f docker-compose.prod.yml -f docker-compose.prod.local.yml up -d mysql
```

В production Compose runtime guard сверяет ожидаемое имя бота, MySQL-базу и Redis DB. Не запускайте dev и prod-контейнеры с одинаковыми токеном/БД/Redis DB. Удалённое развёртывание на VPS пока не входит в этот runbook.

## 4. Dev-режим: создать схему и начальные данные

Только для dev-пути с локальными MySQL/Redis. В production Compose миграции и сиды запускаются сервисом `migrate` в предыдущем блоке.

```powershell
alembic upgrade head
python -m scripts.seed_data
```

Текущая голова миграций: `c4d5e6f7a8b9`.

`seed_data` идемпотентен: создаёт 2 источника (Lenta.ru и РБК), 13 тем, 15 маппингов `source_topic_rubrics` (10 для Lenta и 5 для РБК) и системные блоки `prompt_blocks` для стилей, персон и эмоций. Новые темы и источники подключаются функциями репозитория.

При обновлении существующей БД до `f5b8c2d3a4e6` сначала перенесите legacy-настройки в блоки, остановив бота и воркер:

```powershell
python -m scripts.migrate_legacy_prompts --dry-run
python -m scripts.migrate_legacy_prompts
alembic upgrade head
```

После миграции колонок `post_style`, `post_style_prompt`, `post_emotion`,
`post_emotion_prompt` больше нет.

Для обновления существующей БД используйте `alembic upgrade head`. Актуальная
схема потребления — `consumption_journal`; старые таблицы архива групп и
потребления удалены миграциями Этапов 3 и 12. Исторические миграции сохраняют
свои upgrade/downgrade-ветки, но в текущем runtime этих таблиц нет.

После миграции `cleanup_ttl` удалит просроченные группы, а `cleanup_drafts` —
старые черновики. Бота и воркер на время миграции лучше остановить.

Для старых новостей с пустым `body`:

```powershell
python -m scripts.backfill_news_bodies --limit 200
```

Для проверки сбора воркером создайте тестового клиента, канал и подписки:

```powershell
python -m scripts.seed_test_channel
```

Сид можно запускать повторно; тестовый канал будет найден по `tg_channel_id`. По умолчанию тестовый клиент получает `tg_chat_id=1` и сразу помечается `is_bot_blocked=1`, чтобы не пытаться доставлять ему превью. Для живой проверки задайте реальные `TEST_TG_USER_ID` и `TEST_TG_CHAT_ID`.

## 5. Dev-режим: запустить бота

Этот и следующий шаг относятся только к локальному dev-режиму; в production Compose bot уже запускается контейнером. В dev запускайте модулем из корня проекта, не прямым путём к `bot/main.py`:

```powershell
python -m bot.main
```

При старте бот присылает «✅ NewsShifter запущен и готов к работе» оператору (`OPERATOR_CHAT_ID`) и владельцам каналов; одному чату — одно сообщение.

Откройте Telegram и отправьте боту `/start`: он покажет главное меню. Пользовательские команды, подключение канала, настройки, согласование и публикация описаны в [`user_readme.md`](user_readme.md). Активный канал пользователя хранится в `client_preferences.active_channel_id`.

## 6. Dev-режим: запустить воркер

Для dev откройте второй PowerShell в `E:\TgAI` и активируйте то же окружение. В production Compose Worker уже запущен контейнером:

```powershell
conda activate tgai
```

Затем запустите воркер отдельной командой:

```powershell
arq worker.main.WorkerSettings
```

Воркер запускает сбор при старте и далее каждые 30 секунд; генератор каналов проверяется в секунды 15 и 45; TTL-очистка выполняется раз в час (включая `notification_log` старше 5 дней и `image_cache` старше 7 дней), очистка черновиков — каждые 15 минут, восстановление зависших публикаций (`sending` старше 15 минут) — каждые 5 минут. На канал действует Redis-lock, чтобы цикл генерации не выполнялся параллельно; источники защищены `lock:source`, LLM-роутинг — `lock:routing`. Тихие часы учитываются по часовому поясу канала (`channels.timezone`) с fallback на часовой пояс владельца (`clients.timezone`). В manual-режиме за цикл создаётся до `generate_batch_size` черновиков (по умолчанию 5), в auto — всегда один; порядок выбора групп — FIFO. Минимальный интервал сбора и генерации — 120 секунд, максимальный — 86400 секунд (24 часа); у обоих есть пресеты 2/5/15/30 минут и свой вариант. Группировка при сне всех каналов темы выполняется не чаще раза в час.

Реестр `parsers/registry.py` содержит Lenta и РБК. Collector использует `source_topic_rubrics`; новости дедуплицируются через `news_seen` 72 часа. Production Worker всегда использует `GroupingSplitter`: DeepSeek группирует заголовки полностью или инкрементально, затем Worker сохраняет `grouped_news_sources` как снимок и удаляет исходные `news_items`. `DevSplit` — базовый сборщик и упрощённый алгоритм группировки, он не выбирается production Worker отдельным env-флагом.

Генератор получает тему, заголовок события и все источники; тексты ограничиваются 8 000 UTF-16 units на источник и 32 000 суммарно. Имя издания и URL в prompt не передаются. System prompt собирается из base prompt, выбранных `prompt_blocks` и лимита поста; `drafts.generation_meta` хранит коды/версии блоков, модель и `max_chars`. В manual-режиме обрабатывается до `generate_batch_size` групп за цикл, в auto — одна. Публикация выполняется отдельной ARQ-задачей, повторная загрузка изображений использует `image_cache` (URL → Telegram `file_id`).

### Пользовательские сценарии

Команды, меню, настройки, согласование, публикация и уведомления описаны в [`user_readme.md`](user_readme.md).

## Проверка после запуска

Пользовательские сценарии и проверка работы бота описаны в [`user_readme.md`](user_readme.md).

Техническая проверка:

1. Бот отвечает на `/start`.
2. `python -m scripts.collect_once russia` создаёт или обновляет группы без ошибок.
3. В логах бота и воркера нет необработанных исключений.
4. Проверьте БД:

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
- `parsers/legacy_LentaRu.py` — не подключённый legacy-парсер; production-реестр `parsers/registry.py` использует `parsers/lenta.py` и `parsers/rbc.py`.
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

Для тестов нужны dev-зависимости из `requirements-dev.txt`:

```powershell
python -m pip install -r requirements-dev.txt
```

Тесты не ходят в реальный Telegram/Lenta/РБК/DeepSeek: сетевые вызовы и бот замоканы. Запускайте актуальный набор командой `python -m pytest tests -q`; фиксированное число тестов здесь не указывается.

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

- Интеграция источника `news_tbd`.
- Circuit breaker и расширенная обработка инцидентов DeepSeek.
- VPS-перенос, CI/CD, метрики/трейсинг и нагрузочные тесты; текущий Docker Compose stack запускается на ПК.

## Ограничения текущего состояния

- Production Worker использует реальные DeepSeek API для группировки, генерации и роутинга; нужны `DEEPSEEK_GROUPER_API_KEY`, `DEEPSEEK_GENERATOR_API_KEY` и `DEEPSEEK_ROUTER_API_KEY` либо общий legacy `DEEPSEEK_API_KEY`. `MockLLMClient` используется в тестах, переключателя `USE_STUBS` в runtime нет.
- Подключены источники Lenta.ru и РБК, а также публичные Telegram-каналы через Telethon. Источник `news_tbd` не реализован. Для темы `forces` нет активного маппинга источников.
- Просроченные необработанные группы удаляются без архива; `event_history` хранит якоря событий 14 дней.
- Тесты мокают внешние вызовы; живые проверки Telegram и DeepSeek выполняются отдельно.
- `docker-compose.yml` — dev-инфраструктура (MySQL/Redis); `docker-compose.prod.yml` контейнеризует также bot/worker. На текущем этапе production stack запускается на ПК, VPS-перенос отложен.
