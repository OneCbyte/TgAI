# TgAI

TgAI — заготовка Telegram-ассистента для новостных каналов. Проект собирает новости по темам, сохраняет их в MySQL, группирует в события и в целевой версии предлагает публикации владельцам каналов для ручного или автоматического размещения.

> **Текущее состояние:** реализован базовый каркас и часть блока сбора. Полный UX подключения и настройки каналов, ручное согласование публикаций и боевой модуль DeepSeek пока не реализованы. Описание целевого процесса находится в `uml_diagrams/`.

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

- `bot/main.py`: минимальный бот на aiogram; единственная команда — `/start`, которая регистрирует пользователя.
- `worker/main.py`: ARQ-воркер. Каждые 30 секунд проверяет созревшие темы, раз в час запускает TTL-очистку.
- `parsers/lenta_dev.py`: асинхронный парсер Lenta, возвращающий `contracts.news.NewsItem`.
- `split/dev.py`: сбор новостей через Lenta и **наивная кластеризация — одна новость на один кластер**.
- `db/models.py`, `db/repos.py`: SQLAlchemy-модели схемы v3.1 и операции доступа к БД. Репозитории не коммитят; транзакциями управляет вызывающий код.
- `alembic/env.py`: асинхронное подключение Alembic к MySQL через DSN из `config.settings`.

### Пока не реализовано

- Подключение канала через бота, настройка тем и интервалов, Approve/Reject/Edit черновиков.
- Боевой Split: сбор из нескольких источников, кластеризация через DeepSeek, исправление JSON и fallback.
- Боевой DeepSeek-клиент, retry/circuit breaker, Telegram-пресеты и источник `news_tbd`.
- Ветка выбора реализации по `USE_STUBS` пока не подключена: воркер сейчас напрямую создаёт `DevSplit`.

## Структура проекта

| Путь | Назначение |
|---|---|
| `bot/` | Точка входа Telegram-бота (`python -m bot.main`). |
| `worker/` | ARQ-воркер и cron-задачи. |
| `db/` | Declarative base, модели, async engine/session factory и репозитории. |
| `contracts/` | Контракт новости, ответ кластеризации и протоколы `LLMClient`/`Split`. |
| `parsers/` | Парсеры источников; `lenta_dev.py` — временная реализация. |
| `split/` | `DevSplit` и `SplitStub`. |
| `gen/`, `llm/` | Зарезервированы под генерацию постов и LLM-клиенты. |
| `alembic/` | Миграции схемы MySQL. |
| `scripts/` | Сиды, smoke-проверки, разовый сбор и создание фикстуры. |
| `tests/` | Контрактные и интеграционные тесты. |
| `prompts/` | Шаблоны промптов; реестр заглушек — `STUBS.md`. |
| `docs/` | Реестр Redis-ключей и правила контрактов. |
| `uml_diagrams/` | C4, sequence-диаграммы, ERD и технический стек. |

`db/models.py` описывает 14 таблиц ERD v3.1. Основные правила и владельцы временных заглушек перечислены в `STUBS.md`.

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

Минимально нужно задать настоящий токен Telegram-бота:

```dotenv
BOT_TOKEN=ваш_токен
```

`config.py` читает `.env` при создании `settings`. Поэтому `BOT_TOKEN` обязателен не только для бота: команды Alembic и DB-скрипты тоже импортируют настройки. Не коммитьте `.env`; `.env.example` предназначен только для шаблона.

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

`seed_data` безопасно запускается повторно: источники и темы вставляются через `INSERT IGNORE`.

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
