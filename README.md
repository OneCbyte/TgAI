# NewsShifter

NewsShifter — прототип Telegram-ассистента для новостных каналов. Он собирает новости Lenta.ru по внутренним топикам, группирует одинаковые события, готовит посты с учётом настроек канала и публикует их вручную после согласования или автоматически.

> **Текущее состояние:** реализованы мультиканальность (`owner`/`admin`, инвайты), настройки каналов, персональные уведомления, ручное согласование, контент-настройки (`/length`, `/style`, `/emotions`), публикация с ретраями и кэшем `tg_file_id`, Redis-lock, тихие часы, инциденты и уведомление о запуске. Схема переведена на `grouped_news` + `grouped_news_sources`; Lenta-парсер сохраняет `body` и `snippet`. Реализованы группировка по заголовку (`split/grouping.py`), DeepSeek-клиент, генератор по одной группе со всеми источниками, ссылки на источники, режим сна `/sleep` и пакетная генерация до 5 черновиков за цикл в manual-режиме (FIFO, интервал генерации — от 2 минут до 24 часов). System prompt собирается из блоков `prompt_blocks`: стиль, персона и эмоции; есть `/persona`, кастомные блоки и предпросмотр промпта. При `USE_STUBS=1` используются `DevSplit` и `MockLLMClient`.

Целевой процесс, схема БД и сценарии — в `uml_diagrams/`. Руководство пользователя — [`user_readme.md`](user_readme.md). Следующие задачи — [`TASKS.md`](TASKS.md).

## Архитектура

```text
Telegram ──> bot/ (aiogram) ──> MySQL
                                 ▲
Lenta.ru ──> parsers/lenta.py ──> split/dev.py (fallback)
                                      ▲
                         worker/ (ARQ) ── Redis
```

- **Бот** и **ARQ-воркер** запускаются локально в conda-окружении.
- `docker-compose.yml` поднимает только MySQL 8 и Redis 7; бот и воркер в контейнеры не упакованы.
- MySQL хранит клиентов, каналы, настройки, темы, источники, сырые новости, сгруппированные новости, источники групп, черновики, публикации и задания.
- Redis используется ARQ (очередь/расписание), aiogram FSM и redis-lock. Имена ключей — `redis_keys.py`, реестр — `docs/REDIS_KEYS.md`.
- `contracts/` содержит общие модели данных и протоколы для бота, парсеров, Split и LLM.

### Модель новостей

```text
news_items              — сырые новости источника
    ↓
grouped_news            — уникальная новость/событие после группировки
    ↓
grouped_news_sources    — источники этой группы: title, body, url, source
    ↓
drafts                  — черновики постов канала
    ↓
publications            — результат публикации
```

- `news_items.body` — полный текст источника.
- `news_items.snippet` — короткий лид/подзаголовок из Lenta, до 1000 символов.
- `grouped_news.title` — общий заголовок группы.
- `grouped_news_sources` содержит копии `title`/`body`/`url` источников, чтобы группа была самодостаточной для генератора.
- Отдельный список фактов и таблица мнений в MVP не используются: splitter только группирует новости.

## Что уже реализовано

### Бот и каналы

- `bot/main.py`: aiogram-бот; при запуске задаёт описание, короткое описание и меню команд Telegram.
- `bot/menu.py`, `bot/handlers_main_menu.py`: главное меню, личный кабинет, хаб настроек и раздел «Канал»; навигация редактирует текущее сообщение, а не создаёт новые.
- `/start` открывает главное меню с разделами «Личный кабинет», «Настройки» и «Канал». Переходы между разделами редактируют одно и то же сообщение, а не присылают новые.
- `/connect`: подключение публичного канала. Сначала добавьте бота администратором с правом публикации, затем отправьте username (`@name`) или публичную ссылку `t.me`; после проверки настраиваются темы, интервалы, режим и тихие часы.
- `/list`: показывает каналы, роли и активный канал; кнопка переключает `active_channel_id` пользователя. Повторное нажатие на уже активный канал показывает уведомление, что канал уже добавлен и выбран. Команды `/settings`, `/length`, `/style`, `/emotions`, `/status`, `/new_post`, `/notifications`, `/invite`, `/members` и `/kick` работают с выбранным активным каналом.
- Владелец (`owner`) управляет настройками и участниками; администратор (`admin`) получает доступ к согласованию и созданию постов. Владелец приглашает администраторов одноразовой ссылкой через `/invite`; приглашённый активирует её через `/start`.
- Ручной режим рассылает участникам с включённым персональным флагом согласования превью с кнопками Approve/Reject/Edit. У ручных черновиков есть кнопка «Подогнать под стилизацию (ИИ)»: текст попадает в `grouped_news`, сразу прогоняется через генератор с выбранными style/persona/emotion и возвращается в тот же черновик. Стилизация всегда использует DeepSeek, требует `DEEPSEEK_API_KEY` и не подменяется `MockLLMClient`. После одобрения пост публикуется, а превью удаляется из чатов; после отклонения превью тоже удаляется. В авто-режиме публикация ставится в очередь после генерации.
- `/notifications` показывает и переключает личные уведомления о согласованиях и публикациях. Настройки хранятся отдельно для каждого участника канала.
- `/length`, `/style`, `/persona`, `/emotions` задают контент на канал: лимит длины, оформление, стиль речи и эмоциональный тон. Для стиля/персоны/эмоций используются блоки `prompt_blocks`: системные пресеты (в `/style` — новостной, выжимка и смешанный; в `/persona` — корреспондент, зек, ребёнок, первобытный и Жириновский; в `/emotions` — агрессивный, пессимистичный, оптимистичный, нейтральный и без эмоций) и кастомные блоки канала. Название своей персоны ограничено 32 символами. Если выбран кастомный блок, его текст показывается цитатой в ответе; есть кнопки создания, удаления и предпросмотра всех кастомных промптов канала (без base prompt и системных пресетов).
- `/settings` открывает хаб настроек текущего канала: длина, стиль, персона, эмоции, режим сна, предпросмотр выбранных промптов отдельными блоками (заголовок + цитата, без base prompt) и пункт «Темы и расписание» с мастером сбора/генерации, пакета черновиков, режима публикации, тихих часов и ссылок на источники. В мастере можно вернуться на предыдущий шаг кнопкой «← Назад». Имя канала обновляется из Telegram при `/start`, `/settings` и входе в настройки из меню. Отключение канала находится в разделе «Канал».

### Публикация

- `worker/publishing.py`: отправка одобренных постов, ретраи 429/5xx с backoff, кэш `image_cache` (URL → `tg_file_id`), восстановление зависших `sending` (`recover_stale_publications`, порог 15 минут). `notification_log` пишет `published`, `rights_lost`, `channel_deleted`, `reactivated`, `publish_stale`.
- Лимит ожидающих черновиков общий для всего канала (по умолчанию 50): черновики всех авторов и администраторов учитываются в одном `channel_settings.drafts_limit`.
- Черновики очищаются автоматически: `published` — через час после публикации, остальные — через 3 часа от создания. Если pending больше `drafts_limit`, самые старые pending удаляются до лимита. Вместе с черновиком удаляются его `publications` со статусом не `sending`; Telegram-превью удаляются перед этим.
- `worker/main.py`: ARQ-воркер. Collector запускается каждые 30 секунд, генератор — со сдвигом на 15 секунд относительно collector, TTL-очистка — раз в час, очистка черновиков — каждые 15 минут, восстановление зависших публикаций — раз в 5 минут. `cleanup_ttl` также удаляет `notification_log` старше 5 дней и `image_cache` старше 7 дней. Интервалы сбора и генерации — от 2 минут до 24 часов, у обоих есть свои значения и пресеты. На канал действует Redis-lock, тихие часы учитываются по `clients.timezone`. В manual-режиме генератор создаёт до `generate_batch_size` черновиков за цикл (по умолчанию 5), в auto — всегда один. Worker также исполняет задачи публикации и приоритетной генерации `generate_now` (кнопка «⚡ Сгенерировать сейчас» в главном меню).

### Новости и топики

- `parsers/lenta.py`: production-парсер Lenta (`LentaParser`): async `aiohttp`, `type=1` (только новости), таймаут 15 с, 3 ретрая с backoff, пагинация. В `news_items` сохраняются `title`, `snippet`, `body`, `url`, изображения и дата публикации. Если поисковый API не отдал `text`, парсер дозагружает страницу статьи и извлекает абзацы `topic-body__content-text`.
- `parsers/legacy_LentaRu.py` — исходный legacy-парсер, не импортируется; `parsers/fallback_lenta_legacy.py` — fallback-заглушка.
- Топики кросс-источниковые: `topics` (канонические) + `source_topic_rubrics` (`source_id`, `topic_id`, `rubric_code`). Управление — функции `db.repos.create_topic`/`upsert_source_topic`/`remove_source_topic`/`list_topic_sources`/`list_source_topics`/`get_topic_rubrics`; алиасы `economy→economics`, `tech→science`, `security→forces`.
- `split/dev.py`: fallback-сбор через `LentaParser` по маппингам `source_topic_rubrics` и **наивная группировка — одна новость на одну `grouped_news`**. При создании группы копирует источник в `grouped_news_sources`.
- `split/grouping.py`: production-группировка по заголовку и `snippet` через DeepSeek; полная и инкрементальная (заголовки свежих групп за 2 часа, `existing_grouped_news_id`). System prompt — `prompts/grouping_v1.yaml`. Факты и мнения не выделяются. После успешной группировки исходные `news_items` удаляются, а `news_seen` хранит 72-часовую защиту от повторной вставки.
- `llm/deepseek.py`: клиент DeepSeek с JSON mode, ретраями 429/5xx и отдельной обработкой 402.

### Генерация

- `worker/generation.py` выбирает `grouped_news` для канала в порядке FIFO, загружает все её `grouped_news_sources` и передаёт в генератор `topic`, `grouped_news.title`, `source_title` и полный `source_text` с лимитами 8 000/32 000 символов. Имя издания и URL в промпт не передаются — они нужны только для ссылки-подписи. В manual-режиме за цикл обрабатывается до `generate_batch_size` групп (по умолчанию 5), в auto — одна.
- `gen/generate.py`: `generate_post_from_group()` собирает промпт по всем источникам группы; `prompts/base_prompt.txt` задаёт system-текст, `prompts/generate_post_v1.yaml` — user-шаблон, а `prompts/Style|Persona|Emotion` — системные блоки.
- Генерация использует настройки `/length`, `/style`, `/emotions`; при `USE_STUBS=1` работает `MockLLMClient`, при `USE_STUBS=0` — DeepSeek.

### Ссылки на источники и режим сна

- `show_source_links` настраивается в `/settings` кнопкой-переключателем `✅ Показывать` / `❌ Не показывать`; сохранение — кнопкой «Готово».
- Внизу поста и в превью: один источник — кликабельная ссылка, несколько — первый источник + `и ещё N`. Сырой URL и разделитель `— URL` не выводятся.
- Автоматический link preview Telegram для постов и превью отключён: ссылка остаётся кликабельной, но карточка источника под постом не появляется.
- `drafts.source_links` хранит снимок источников; выключение настройки не убирает ссылки из уже созданных черновиков.
- `/sleep` ставит канал на паузу автогенерации; сбор новостей продолжается, а группировка во сне выполняется не чаще раза в час, чтобы наполнять буфер для summarize.
- `/new_post` и ручное согласование работают в режиме сна.

### Схема БД

- `db/models.py`, `db/repos.py`: SQLAlchemy-модели **ERD v4.0 + prompt_blocks (25 таблиц)**.
- Ключевые таблицы: `news_items`, `news_seen`, `grouped_news`, `grouped_news_sources`, `grouped_news_buffer`, `grouped_news_consumption`, `drafts`, `publications`.
- `grouped_news` содержит `title`, `fingerprint`, `status`, TTL 2 часа.
- `grouped_news_sources` содержит копии `title`/`body`/`url`/`image_urls` источников.
- `news_seen` хранит дедупликацию 72 часа, `grouped_news_buffer` — снимки необработанных групп на 6 часов, `grouped_news_consumption` — какие каналы уже получили группу.
- `publications.draft_id` nullable; `sent`/`failed` publications удаляются вместе с черновиком, `sending` защищает незавершённую публикацию.
- Черновики: TTL 3 часа, published — 1 час, pending ограничены `drafts_limit`.
- `notification_log` удаляется через 5 дней, `image_cache` — через 7 дней.
- `channel_settings` содержит `sleep_enabled`, `show_source_links`, `collect_interval_sec`/`generate_interval_sec` (120–86400 секунд), `generate_batch_size` и выбранные `style_block_id`/`persona_block_id`/`emotion_block_id`.
- `prompt_blocks` хранит системные и кастомные блоки промпта; `drafts.source_links` — JSON-снимок ссылок, `drafts.generation_meta` — коды/версии блоков, модель и `max_chars`.
- Текущая миграция: `b8d4e6f2a1c3`.
- `alembic/env.py`: асинхронное подключение Alembic к MySQL через DSN из `config.settings`.

### Надёжность и сервисные события

- `my_chat_member`: `restricted`/`left`/`kicked` → канал на паузе/`removed`, job paused, запись в `notification_log`, уведомление владельцу с кнопкой «Перепроверить».
- Инциденты генерации: `consecutive_failures`/`last_error`/`error_notified_at`; оператор (`OPERATOR_CHAT_ID`) получает уведомление один раз на инцидент.
- При старте (`python -m bot.main`) бот отправляет «✅ NewsShifter запущен и готов к работе» оператору (`OPERATOR_CHAT_ID`) и всем владельцам каналов. Один чат получает сообщение один раз; заблокировавшие бота пропускаются, сбой уведомления не мешает polling.
- `chat not found` или `Forbidden` при старте/превью помечает клиента `is_bot_blocked=1`; повторные попытки пропускаются. Любое взаимодействие пользователя с ботом сбрасывает флаг.

## В разработке

- Telegram-пресеты и источник `news_tbd`.
- Circuit breaker и расширенная обработка инцидентов DeepSeek.

## Ограничения прототипа

- `USE_STUBS=1` включает fallback `DevSplit` (одна новость = одна группа) и `MockLLMClient`.
- Для `USE_STUBS=0` нужен `DEEPSEEK_API_KEY`; без ключа запросы к DeepSeek завершатся ошибкой.
- «Силовые структуры» (`forces`) пока без источника: в Lenta `bloc` 1–9 его нет, поэтому топик скрыт из picker'а (алиас `security` сохранён для совместимости подписок).
- У пользователя может быть несколько доступных каналов. Активный канал хранится в `client_preferences.active_channel_id`; если доступ к нему потерян, бот выбирает другой доступный канал. `/list` позволяет переключить активный канал, остальные команды канального управления работают с ним.
- Членство и роль хранятся в `channel_members` (`owner`/`admin`). Ссылки-приглашения одноразовые и ограничены по времени. `notify_approvals` и `notify_publications` — личные флаги каждого участника; `channel_settings.notify_publications` задаёт только начальное значение для новых участников.

## Структура проекта

| Путь | Назначение |
|---|---|
| `bot/` | Точка входа Telegram-бота (`python -m bot.main`) и уведомление о запуске. |
| `worker/` | ARQ-воркер и cron-задачи. |
| `db/` | Declarative base, модели, async engine/session factory и репозитории. |
| `redis_keys.py` | Реестр имён Redis-ключей (lock, fetch, breaker, fsm). |
| `notifications.py` | Уведомления чата и оператора. |
| `contracts/` | Контракт новости, ответ Split и протоколы `LLMClient`/`Split`/`NewsParser`. |
| `parsers/` | `lenta.py` — production Lenta; `legacy_LentaRu.py`/`fallback_lenta_legacy.py` — legacy/fallback; `registry.py` — реестр парсеров. |
| `split/` | `DevSplit` (fallback), `grouping.py` (production-группировка) и `SplitStub`. |
| `gen/`, `llm/` | Генерация постов, `MockLLMClient` и `DeepSeekClient`. |
| `alembic/` | Миграции схемы MySQL. |
| `scripts/` | Сиды, smoke-проверки, разовый сбор и создание фикстуры. |
| `tests/` | Контрактные и интеграционные тесты; guard на `_test`-БД. |
| `prompts/` | Шаблоны промптов; реестр заглушек — `STUBS.md`. |
| `docs/` | Реестр Redis-ключей и правила контрактов. |
| `uml_diagrams/` | C4, sequence-диаграммы, ERD v4.0 и технический стек. |

`db/models.py` описывает 25 таблиц: ERD v4.0 + `prompt_blocks` + retention-таблицы. Основные правила и владельцы временных заглушек перечислены в `STUBS.md`.

## Требования

- Python 3.11 (в проверенном окружении установлен Python 3.11.18; это согласуется с `numpy==1.24.4` и `pandas==2.0.3` в `requirements.txt`).
- Conda (рекомендуемый способ запуска локальной разработки на Windows).
- Docker Desktop с работающим Linux Engine — для MySQL и Redis.
- MySQL 8.0, Redis 7.

Зависимости приложения зафиксированы в `requirements.txt`: aiogram, SQLAlchemy async, Alembic, aiomysql, ARQ, Redis и pydantic-settings. Для тестов дополнительно нужны `pytest` и `pytest-asyncio` — сейчас они не перечислены в `requirements.txt`.

## Локальный запуск

### 1. Создать окружение и установить зависимости

В PowerShell из корня проекта:

```powershell
conda create -n tgai python=3.11
conda activate tgai
python -m pip install -r requirements.txt
```

Если окружение уже создано, достаточно активировать его и установить актуальные зависимости:

```powershell
conda activate tgai
python -m pip install -r requirements.txt
```

Проверяйте, что `python` и команды `alembic`/`arq` запускаются из `E:\Anaconda\envs\tgai`, а не из base.

### 2. Настроить `.env`

Скопируйте шаблон в корень проекта и заполните `BOT_TOKEN`:

```powershell
Copy-Item .env.example .env
notepad .env
```

Задайте настоящий токен и при необходимости прокси. Для локальной разработки оставьте `USE_STUBS=1`:

```dotenv
BOT_TOKEN=ваш_токен
PROXY_URL=
MYSQL_DSN=mysql+aiomysql://tgai:tgai@localhost:3306/tgai
REDIS_URL=redis://localhost:6379/0
DEEPSEEK_API_KEY=
USE_STUBS=1
OPERATOR_CHAT_ID=
```

`config.py` читает `.env` при создании `settings`. Поэтому `BOT_TOKEN` обязателен не только для бота: команды Alembic и DB-скрипты тоже импортируют настройки. Не коммитьте `.env`; `.env.example` предназначен только для шаблона. `OPERATOR_CHAT_ID` (необязательно) — chat_id оператора для инцидентов и уведомления о запуске. `USE_STUBS=0` включает `DeepSeekClient` и `GroupingSplitter`; для этого нужен `DEEPSEEK_API_KEY`.

### 3. Запустить MySQL и Redis

```powershell
docker compose up -d
docker compose ps
```

Убедитесь, что оба сервиса healthy. Если `docker` не подключается к `desktop-linux`, сначала запустите Docker Desktop и дождитесь запуска Engine.

`docker-compose.yml` публикует MySQL на `localhost:3306` и Redis на `localhost:6379`. Bot и worker запускаются отдельно в активном conda-окружении.

### 4. Применить миграции и заполнить справочники

```powershell
alembic upgrade head
python -m scripts.seed_data
```

`seed_data` безопасно запускается повторно: источники и темы вставляются через `INSERT IGNORE`, а маппинги `source_topic_rubrics` — через `upsert_source_topic`. После миграций `seed_data` заполняет 9 рубрик Lenta + `all`, алиасы и display_name источников.

Для тестового активного канала, подписанного на темы `russia` и `economics`:

```powershell
python -m scripts.seed_test_channel
```

### 5. Запустить процессы

В отдельных терминалах, из корня проекта и с активным `tgai`:

```powershell
python -m bot.main
```

```powershell
arq worker.main.WorkerSettings
```

### Работа с ботом

1. Отправьте `/start`, чтобы открыть главное меню: «Личный кабинет», «Настройки», «Канал».
2. Для подключения канала используйте `/connect`: добавьте бота администратором с правом публикации, отправьте `@username` публичного канала и выберите темы, интервалы, размер пакета драфтов, режим и тихие часы.
3. Если доступно несколько каналов, откройте `/list` и выберите активный. Выбор сохраняется отдельно для каждого пользователя в `client_preferences.active_channel_id`.
4. Владелец (`owner`) управляет настройками и участниками; администратор (`admin`) может работать с черновиками и включать режим сна. Владелец создаёт инвайт через `/invite`; администратор присоединяется по одноразовой ссылке и `/start`.
5. В режиме **manual** участники с включённым `notify_approvals` получают превью с кнопками Approve, Reject и Edit. У ручных черновиков также есть кнопка «Подогнать под стилизацию (ИИ)». После Approve или Reject превью удаляется из чатов. В режиме **auto** публикация ставится в очередь после генерации. `/notifications` управляет личными уведомлениями о согласованиях и публикациях для текущего участника.

Команды:

В меню команд Telegram видны только `/start`, `/sleep` и `/settings`. Остальные команды скрыты из подсказки, но работают при ручном вводе.

- `/start` — главное меню с разделами «Личный кабинет», «Настройки» и «Канал».
- `/connect` — подключить канал и настроить его.
- `/list` — список каналов и выбор активного.
- `/settings` — хаб настроек активного канала (доступно владельцу).
- `/length` — длина поста: короткий (<400), средний (<800), длинный (<1600) или свой размер.
- `/style` — оформление: системные блоки, свой блок или предпросмотр своих промптов.
- `/persona` — стиль речи: системные блоки, свой блок или предпросмотр своих промптов.
- `/emotions` — эмоциональный тон: системные блоки, свой блок или предпросмотр своих промптов.
- `/status` — состояние канала, выбранные блоки, размер очереди на генерацию, следующий запуск и время последнего сбора/группировки. Время показывается в часовом поясе клиента (`clients.timezone`).
- `/new_post` — создать ручной черновик для активного канала.
- `/notifications` — включить/выключить свои уведомления.
- `/invite` — создать ссылку для приглашения администратора (владелец).
- `/members` — список участников активного канала (владелец).
- `/kick` — удалить администратора из активного канала (владелец).
- `/sleep` — включить/выключить режим сна канала (владелец и администратор).
- `/clear_queue` — очистить очередь на генерацию текущего канала (владелец и администратор).
- `/unlink` — отключить канал или покинуть его.

### Главное меню

`/start` открывает три раздела:

- **Личный кабинет** — текущий канал и роль, `/connect`, `/list`, `/notifications`, настройки, участники и приглашение администратора. Owner-only кнопки скрыты от администраторов; кнопка «Покинуть канал» находится в разделе «Канал».
- Главное меню показывает очередь на генерацию, кнопку **«⚡ Сгенерировать сейчас»** и кнопку **«🧹 Очистить очередь»**. Первая ставит приоритетную ARQ-задачу `generate_now`, вторая очищает очередь текущего канала через `grouped_news_consumption.kind='skipped'`. Кнопки главного меню расположены в две колонки.
- **Настройки** — `/length`, `/style`, `/persona`, `/emotions`, режим сна, «Системный промпт» (style + persona + emotion + лимит, без base) и мастер «Темы и расписание».
- **Канал** — `/new_post`, `/status`, режим сна, отключение/выход из канала и «🔄 Обновить». У администратора кнопка называется «Покинуть канал».

Переходы между разделами редактируют одно сообщение. Кнопка «← Назад» возвращает на предыдущий уровень. «Выход» есть только в главном меню. Если канал не подключён, главное меню показывает подключение и подсказку; настройки и раздел канала недоступны.

В мастере «Темы и расписание» (из `/settings`) интервалы сбора и генерации выбираются из пресетов 2, 5, 15 и 30 минут или задаются вручную в минутах (до 24 часов). Если выбран свой интервал, он показывается в меню цитатой. После интервалов выбирается размер пакета черновиков (1–5, только для manual; в auto всегда 1), затем режим и тихие часы. Тихие часы можно выключить, выбрать 23:00–08:00, 00:00–07:00 или задать свой диапазон `ЧЧ:ММ–ЧЧ:ММ`; свой диапазон показывается цитатой. В конце — кнопка-переключатель `✅ Показывать` / `❌ Не показывать` для ссылок на источники; настройка сохраняется кнопкой «Готово». Ссылки добавляются внизу поста и сохраняются в `drafts.source_links`.

`/unlink` владельца не удаляет историю: канал помечается `removed`, участники отключаются, незавершённые черновики становятся `expired`, режим сна сбрасывается. Повторное `/connect` реактивирует канал.

Лимит ожидающих черновиков общий на канал (по умолчанию 50): учитываются все черновики, независимо от автора. При превышении лимита очистка удаляет самые старые pending. Персональные флаги участников не меняют настройки других участников.

Разовый сбор одной темы без ARQ-воркера:

```powershell
python -m scripts.collect_once russia
```

Без аргумента `collect_once` использует тему `russia`.

## Сиды, фикстуры и smoke-скрипты

- `python -m scripts.seed_data` — источники, темы и маппинги `source_topic_rubrics`.
- `python -m scripts.seed_test_channel` — тестовый клиент, канал, настройки и подписки.
- `python -m scripts.smoke_db` — проверяет upsert клиента, дедупликацию новости и подсчёт по темам; записывает данные в БД.
- `python -m scripts.dump_fixture` — делает реальный запрос к Lenta и сохраняет JSON в `tests/fixtures/lenta.json`.
- `parsers/legacy_LentaRu.py` — исходный legacy-парсер (бывший `LentaRu.py`), не импортируется; `parsers/fallback_lenta_legacy.py` — fallback-заглушка.

## Тесты

Установите тестовые зависимости (их нет в `requirements.txt`):

```powershell
python -m pip install pytest pytest-asyncio
```

Тесты работают только с тестовой БД: `tests/conftest.py` завершает запуск с
`REFUSE: не тестовая БД`, если имя БД в `MYSQL_DSN` не заканчивается на `_test`.

```powershell
docker exec tgai-mysql mysql -uroot -proot -e "CREATE DATABASE IF NOT EXISTS tgai_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci; GRANT ALL ON tgai_test.* TO 'tgai'@'%'; FLUSH PRIVILEGES;"
$env:MYSQL_DSN="mysql+aiomysql://tgai:tgai@localhost:3306/tgai_test"
alembic upgrade head
python -m pytest tests -q
```

Перед каждым тестом `tests/conftest.py` очищает прикладные таблицы (включая `channel_members`, `channel_invites`, `draft_previews`, `client_preferences`, `source_topic_rubrics`, `image_cache`) и заново применяет сиды `topics`/`sources`/маппинги. Сеть и Telegram мокаются (`AsyncMock`); реальные вызовы Lenta/DeepSeek не выполняются.

## Документация и диаграммы

- Руководство пользователя — [`user_readme.md`](user_readme.md).
- Следующие задачи — [`TASKS.md`](TASKS.md).
- ERD v4.0 — `uml_diagrams/NewsShifter ERD.txt`.
- C4 context/container — `uml_diagrams/NewsShifter uml c4 context level.txt` и `...container level.txt`.
- Happy path — `uml_diagrams/NewsShifter Happy path sequence.txt`.
- Сервисные события — `uml_diagrams/NewsShifter Other cases sequence.txt`.
- Новые сценарии:
  - `NewsShifter Grouping full sequence.txt`;
  - `NewsShifter Grouping incremental sequence.txt`;
  - `NewsShifter Generator data flow.txt`;
  - `NewsShifter Source links sequence.txt`;
  - `NewsShifter Sleep lifecycle.txt`.
- Контракты — `contracts/`, правила — `docs/CONTRACTS.md`.
- Контракт сплиттера/группировщика — `docs/SPLITTER_CONTRACT.md`, примеры — `docs/examples/grouping/`.
- Контракт генератора постов — `docs/GENERATOR_CONTRACT.md`, примеры — `docs/examples/generator/`.
- Заглушки и владельцы — `STUBS.md`.
- Redis-ключи — `docs/REDIS_KEYS.md`.

## Лицензия и статус

Проект находится в стадии MVP. Ссылки на источники и режим сна реализованы; не подключены Telegram-пресет, источник `news_tbd` и circuit breaker для DeepSeek.
