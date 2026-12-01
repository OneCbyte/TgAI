# Запуск NewsShifter локально (Windows / PowerShell)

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

Для локальной разработки удобно оставить `USE_STUBS=1`: сбор работает, но группировка идёт через `DevSplit` (одна новость = одна группа), а текст поста — детерминированная заглушка `MockLLMClient` (кроме ручной стилизации, которая всегда ходит в DeepSeek).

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

Текущая голова миграций: `b8d4e6f2a1c3`.

`seed_data` идемпотентен: создаёт 3 источника, 13 тем (9 рубрик Lenta + «Все рубрики» + алиасы `security`/`economy`/`tech`), 10 маппингов `source_topic_rubrics` (Lenta `bloc` 0–9) и системные блоки `prompt_blocks` для стиля, персоны и эмоций. Новые топики и источники подключаются функциями `db.repos.create_topic` и `upsert_source_topic`.

При обновлении существующей БД до `f5b8c2d3a4e6` сначала перенесите legacy-настройки в блоки, остановив бота и воркер:

```powershell
python -m scripts.migrate_legacy_prompts --dry-run
python -m scripts.migrate_legacy_prompts
alembic upgrade head
```

После миграции колонок `post_style`, `post_style_prompt`, `post_emotion`,
`post_emotion_prompt` больше нет.

При обновлении до `a7c9e1f3b5d2` сначала сделайте бэкап БД. Миграция:

- создаёт `news_seen`, `grouped_news_buffer`, `grouped_news_consumption`;
- добавляет `grouped_news_sources.image_urls`;
- делает `publications.draft_id` nullable с `ON DELETE SET NULL`;
- заполняет `news_seen` и `grouped_news_consumption` из текущих данных;
- сокращает TTL существующих `grouped_news` до 12 часов.

Миграция `b8d4e6f2a1c3` дополнительно:

- снижает TTL `grouped_news` до 2 часов;
- снижает TTL `grouped_news_buffer` до 6 часов;
- добавляет `skipped` в `grouped_news_consumption.kind` для `/clear_queue`.

После миграции первый `cleanup_ttl` архивирует и удалит старые группы, а `cleanup_drafts` — старые черновики. Бота и воркер на время миграции лучше остановить.

Для старых новостей с пустым `body`:

```powershell
python -m scripts.backfill_news_bodies --limit 200
```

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

При старте бот присылает «✅ NewsShifter запущен и готов к работе» оператору (`OPERATOR_CHAT_ID`) и владельцам каналов; одному чату — одно сообщение.

Откройте Telegram и отправьте боту `/start`: он покажет главное меню. Пользовательские команды, подключение канала, настройки, согласование и публикация описаны в [`user_readme.md`](user_readme.md). Активный канал пользователя хранится в `client_preferences.active_channel_id`.

## 6. Запустить воркер

Откройте второй PowerShell в `E:\TgAI` и активируйте то же окружение:

```powershell
conda activate tgai
```

Затем запустите воркер отдельной командой:

```powershell
arq worker.main.WorkerSettings
```

Воркер запускает сбор при старте и далее каждые 30 секунд; генератор каналов проверяется в секунды 15 и 45; TTL-очистка выполняется раз в час (включая `notification_log` старше 5 дней и `image_cache` старше 7 дней), очистка черновиков — каждые 15 минут, восстановление зависших публикаций (`sending` старше 15 минут) — каждые 5 минут. На канал действует Redis-lock, чтобы цикл генерации не выполнялся параллельно. Тихие часы учитываются в генерации по часовому поясу владельца (`clients.timezone`). В manual-режиме за цикл создаётся до `generate_batch_size` черновиков (по умолчанию 5), в auto — всегда один; порядок выбора групп — FIFO. Минимальный интервал сбора и генерации — 120 секунд, максимальный — 86400 секунд (24 часа); у обоих есть пресеты 2/5/15/30 минут и свой вариант. Группировка при сне всех каналов темы выполняется не чаще раза в час.

При `USE_STUBS=1` для сбора используется `DevSplit` с `LentaParser` (async, `type=1`, ретраи, пагинация) и fallback-схемой «одна новость — одна `grouped_news`». Если поисковый API не отдал полный текст, парсер дозагружает страницу статьи и извлекает абзацы `topic-body__content-text`. При создании группы источник копируется в `grouped_news_sources` (`title`, `body`, `url`, `image_urls`), после чего исходный `news_items` удаляется, а `news_seen` хранит дедупликацию 72 часа.

При `USE_STUBS=0` используется `GroupingSplitter`: группировка по заголовку и `snippet` через DeepSeek, полная и инкрементальная. Для существующих групп передаются заголовки за 2 часа; новые источники добавляются в `grouped_news_sources`. После успешной группировки исходные `news_items` удаляются. Сбор при этом не меняется: `GroupingSplitter` наследует `collect` у `DevSplit`, отличие только в `cluster`.

Генерация использует настройки `/length`, `/style`, `/persona`, `/emotions` и `grouped_news` со всеми источниками: `topic`, `grouped_news.title`, `source_title`, полный `body` с лимитами 8 000/32 000 символов. Имя издания и URL в промпт не передаются: ссылку добавляет публикация через `show_source_links`. System prompt собирается из `prompts/base_prompt.txt` и блоков `prompt_blocks` (стиль + персона + эмоции + лимит длины); тексты блоков загружаются seed-скриптом из `prompts/Style|Persona|Emotion`. `drafts.generation_meta` хранит коды/версии блоков, модель и `max_chars`, без legacy-полей. В manual-режиме за цикл обрабатывается до `generate_batch_size` групп (по умолчанию 5), в auto — одна; группы выбираются FIFO. При `USE_STUBS=1` работает `MockLLMClient`, при `USE_STUBS=0` — DeepSeek. Публикация — отдельная ARQ-задача с кэшем `image_cache` (URL → `tg_file_id`).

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

Тесты не ходят в реальный Telegram/Lenta/DeepSeek: сеть и бот замоканы (`AsyncMock`). Последний полный прогон — **261 passed**.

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

- `USE_STUBS=1` по умолчанию: `DevSplit` (одна новость = одна `grouped_news`) и `MockLLMClient`; для реальной группировки и автогенерации нужны `USE_STUBS=0` и `DEEPSEEK_API_KEY`. Ручная стилизация `/new_post` всегда использует DeepSeek и не зависит от `USE_STUBS`.
- Источник новостей пока один — Lenta. Топик `forces` скрыт из picker'а: в Lenta `bloc` 1–9 нет подходящей рубрики.
- В тестах внешние вызовы замоканы; живые проверки Telegram и DeepSeek выполняются вручную.
- Бот и воркер запускаются локально; в Docker подняты только MySQL и Redis.
