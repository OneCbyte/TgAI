# TgAI

TgAI — прототип Telegram-ассистента для новостных каналов. Он собирает новости Lenta.ru по выбранным темам, группирует их в события, создаёт тексты постов и публикует их вручную после согласования владельцем или автоматически.

> **Текущее состояние:** реализованы подключение и настройка публичного канала, команды управления, ручное согласование черновиков и очередь публикации. Сбор идёт через `LentaParser`, кластеризация — через `DevSplit` (одна новость — один кластер), генерация — локальный `MockLLMClient`. Боевой DeepSeek-клиент и production-кластеризация ещё не реализованы; при `USE_STUBS=0` worker завершает startup с `NotImplementedError`. Целевой процесс и схемы см. в `uml_diagrams/`.

## Архитектура

```text
Telegram ──> bot/ (aiogram) ──> MySQL
                                 ▲
Lenta.ru ──> parsers/lenta_dev.py ──> split/dev.py
                                      ▲
                         worker/ (ARQ) ── Redis
```

- **Бот** и **ARQ-воркер** запускаются локально в conda-окружении.
- `docker-compose.yml` поднимает только MySQL 8 и Redis 7; бот и воркер в контейнеры не упакованы.
- MySQL хранит клиентов, каналы, настройки, темы, источники, новости, кластеры, черновики, публикации и задания.
- Redis используется ARQ для расписания и очереди задач. Планируемые ключи описаны в `docs/REDIS_KEYS.md`.
- `contracts/` содержит общие модели данных и протоколы для бота, парсеров, Split и LLM.

### Что сейчас реализовано

- `bot/main.py`: aiogram-бот; при запуске задаёт описание, короткое описание и меню команд Telegram.
- `/connect`: подключение публичного канала. Сначала добавьте бота администратором с правом публикации, затем отправьте username (`@name`) или публичную ссылку `t.me`; после проверки настраиваются темы, интервалы и режим.
- `/list`: показывает каналы, роли и активный канал; кнопка переключает `active_channel_id` пользователя. Команды `/settings`, `/status`, `/new_post`, `/notifications`, `/invite` и `/members` работают с выбранным активным каналом.
- Владелец (`owner`) управляет настройками и участниками; администратор (`admin`) получает доступ к согласованию и созданию постов. Владелец приглашает администраторов одноразовой ссылкой через `/invite`; приглашённый активирует её через `/start`.
- Ручной режим рассылает участникам с включённым персональным флагом согласования превью с кнопками Approve/Reject/Edit. После одобрения пост публикуется; в авто-режиме публикация ставится в очередь после генерации.
- `/notifications` показывает и переключает личные уведомления о согласованиях и публикациях. Настройки хранятся отдельно для каждого участника канала.
- Лимит ожидающих черновиков общий для всего канала: черновики всех авторов и администраторов учитываются в одном `channel_settings.drafts_limit`.
- `worker/main.py`: ARQ-воркер. Collector запускается каждые 30 секунд, генератор — со сдвигом на 15 секунд относительно collector, TTL-очистка — раз в час. Worker также исполняет задачу публикации.
- `parsers/lenta.py`: production-парсер Lenta (`LentaParser`): async `aiohttp`, `type=1` (только новости), таймаут 15 с, 3 ретрая с backoff, пагинация. `parsers/legacy_LentaRu.py` — исходный legacy-парсер, `parsers/fallback_lenta_legacy.py` — fallback-заглушка.
- Топики кросс-источниковые: `topics` (канонические) + `source_topic_rubrics` (`source_id`, `topic_id`, `rubric_code`). Управление — функции `db.repos.create_topic`/`upsert_source_topic`/`remove_source_topic`/`list_topic_sources`/`list_source_topics`/`get_topic_rubrics`; алиасы `economy→economics`, `tech→science`, `security→forces`.
- `split/dev.py`: сбор новостей через Lenta и **наивная кластеризация — одна новость на один кластер**.
- `gen/` и `llm/mock.py`: генерация постов с локальной детерминированной заглушкой, без обращения к LLM API.
- `worker/publishing.py`: отправка одобренных постов, обработка повторного запуска и ошибок Telegram; при недоступности прав канал приостанавливается.
- `db/models.py`, `db/repos.py`: SQLAlchemy-модели схемы v3.1 и операции доступа к БД. Репозитории не коммитят; транзакциями управляет вызывающий код.
- `alembic/env.py`: асинхронное подключение Alembic к MySQL через DSN из `config.settings`.

### Ограничения прототипа

- Боевой Split, сбор из нескольких источников и кластеризация через DeepSeek пока не реализованы.
- Боевой DeepSeek-клиент, retry/circuit breaker, Telegram-пресеты и источник `news_tbd` пока отсутствуют.
- `USE_STUBS=1` включает `MockLLMClient`; при `USE_STUBS=0` worker пока не запускается и выдаёт `NotImplementedError`.
- У пользователя может быть несколько доступных каналов. Активный канал хранится в `client_preferences.active_channel_id`; если доступ к нему потерян, бот выбирает другой доступный канал. `/list` позволяет переключить активный канал, остальные команды канального управления работают с ним.
- Членство и роль хранятся в `channel_members` (`owner`/`admin`). Ссылки-приглашения одноразовые и ограничены по времени. `notify_approvals` и `notify_publications` — личные флаги каждого участника; `channel_settings.notify_publications` задаёт только начальное значение для новых участников.

## Структура проекта

| Путь | Назначение |
|---|---|
| `bot/` | Точка входа Telegram-бота (`python -m bot.main`). |
| `worker/` | ARQ-воркер и cron-задачи. |
| `db/` | Declarative base, модели, async engine/session factory и репозитории. |
| `contracts/` | Контракт новости, ответ кластеризации и протоколы `LLMClient`/`Split`. |
| `parsers/` | Парсеры источников; `lenta_dev.py` — временная реализация. |
| `split/` | `DevSplit` и `SplitStub`. |
| `gen/`, `llm/` | Генерация постов и клиенты LLM; сейчас используется локальный `MockLLMClient`. |
| `alembic/` | Миграции схемы MySQL. |
| `scripts/` | Сиды, smoke-проверки, разовый сбор и создание фикстуры. |
| `tests/` | Контрактные и интеграционные тесты. |
| `prompts/` | Шаблоны промптов; реестр заглушек — `STUBS.md`. |
| `docs/` | Реестр Redis-ключей и правила контрактов. |
| `uml_diagrams/` | C4, sequence-диаграммы, ERD и технический стек. |

`db/models.py` описывает 19 таблиц ERD v3.3. Основные правила и владельцы временных заглушек перечислены в `STUBS.md`.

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
USE_STUBS=1
```

`config.py` читает `.env` при создании `settings`. Поэтому `BOT_TOKEN` обязателен не только для бота: команды Alembic и DB-скрипты тоже импортируют настройки. Не коммитьте `.env`; `.env.example` предназначен только для шаблона. `USE_STUBS=0` пока не включает боевую модель — worker завершит запуск с `NotImplementedError`.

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

`seed_data` безопасно запускается повторно: источники и темы вставляются через `INSERT IGNORE`, а маппинги `source_topic_rubrics` — через `upsert_source_topic`. После миграций `seed_data` заполняет 9 рубрик Lenta + `all` и алиасы.

Для тестового активного канала, подписанного на темы `russia` и `economy`:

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

1. Отправьте `/start`, чтобы увидеть описание, активный канал и команды.
2. Для подключения канала используйте `/connect`: добавьте бота администратором с правом публикации, отправьте `@username` публичного канала и выберите темы, интервалы и режим.
3. Если доступно несколько каналов, откройте `/list` и выберите активный. Выбор сохраняется отдельно для каждого пользователя в `client_preferences.active_channel_id`.
4. Владелец (`owner`) управляет настройками и участниками; администратор (`admin`) может работать с черновиками. Владелец создаёт инвайт через `/invite`; администратор присоединяется по одноразовой ссылке и `/start`.
5. В режиме **manual** участники с включённым `notify_approvals` получают превью с кнопками Approve, Reject и Edit. В режиме **auto** публикация ставится в очередь после генерации. `/notifications` управляет личными уведомлениями о согласованиях и публикациях для текущего участника.

Команды:

- `/start` — описание и список команд.
- `/connect` — подключить канал и настроить его.
- `/list` — список каналов и выбор активного.
- `/settings` — настроить активный канал (доступно владельцу).
- `/status` — состояние активного канала.
- `/new_post` — создать ручной черновик для активного канала.
- `/notifications` — включить/выключить свои уведомления.
- `/invite` — создать ссылку для приглашения администратора (владелец).
- `/members` — список участников активного канала (владелец).
- `/unlink` — отключить канал или покинуть его.

Лимит ожидающих черновиков общий на канал: учитываются все черновики, независимо от автора. Персональные флаги участников не меняют настройки других участников.

Разовый сбор одной темы без ARQ-воркера:

```powershell
python -m scripts.collect_once russia
```

Без аргумента `collect_once` использует тему `russia`.

## Сиды, фикстуры и smoke-скрипты

- `python -m scripts.seed_data` — источники и темы.
- `python -m scripts.seed_test_channel` — тестовый клиент, канал, настройки и подписки.
- `python -m scripts.smoke_db` — проверяет upsert клиента, дедупликацию новости и подсчёт по темам; записывает данные в БД.
- `python -m scripts.dump_fixture` — делает реальный запрос к Lenta и сохраняет JSON в `tests/fixtures/lenta.json`.
- `scripts/lenta_reference.py` — перенесённый справочник параметров старого парсера. Он содержит код запроса к Lenta на уровне модуля; не импортируйте и не запускайте его как обычный модуль без необходимости.

## Тесты

Установите тестовые зависимости в активное окружение:

```powershell
python -m pip install pytest pytest-asyncio
```

Контрактные тесты не обращаются к сети или БД:

```powershell
python -m pytest tests/test_contracts.py -v
```

`tests/test_repos.py` — интеграционные тесты с реальной БД:

```powershell
python -m pytest tests/test_repos.py -v
```

> **Важно:** интеграционная фикстура очищает `notification_log`, `publications`, `drafts`, `event_clusters`, `news_items`, `jobs`, `channel_topics`, `channel_settings`, `channels` и `clients`; `topics` и `sources` остаются как справочники-сиды. Запускайте её только против локальной тестовой БД, не против общей или production-базы.

## Контракты и заглушки

- Контракты новостей и кластеризации лежат в `contracts/news.py` и `contracts/clusters.py`.
- Протоколы модулей — в `contracts/interfaces.py`.
- Новое поле контракта добавляется с безопасным default; переименование существующих полей запрещено.
- Изменения контрактов проходят совместным PR с Романом и профильным владельцем.
- Заглушки, владельцы и правила замены — `STUBS.md`.
- Redis-ключи и их владельцы — `docs/REDIS_KEYS.md`.
- Диаграммы процесса и схемы — в `uml_diagrams/`.
