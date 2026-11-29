# TgAI

TgAI — прототип Telegram-ассистента для новостных каналов. Он собирает новости Lenta.ru по выбранным темам, группирует их в события, создаёт тексты постов и публикует их вручную после согласования владельцем или автоматически.

> **Текущее состояние:** реализованы подключение и настройка публичного канала, команды управления, ручное согласование черновиков и очередь публикации. Сбор и кластеризация пока используют `LentaDevParser` и `DevSplit` (одна новость — один кластер), генерация — локальный `MockLLMClient`. Боевой DeepSeek-клиент и production-кластеризация ещё не реализованы; при `USE_STUBS=0` worker завершает startup с `NotImplementedError`. Целевой процесс и схемы см. в `uml_diagrams/`.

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

- `bot/main.py`: aiogram-бот с командами `/start`, `/connect`, `/settings`, `/status`, `/list`, `/unlink` и обработчиками черновиков.
- `/connect`: подключение публичного канала. Сначала добавьте бота администратором с правом публикации, затем отправьте username (`@name`) или публичную ссылку `t.me`. После проверки прав настраиваются темы, интервалы и режим.
- `/list`: список всех каналов владельца. `/unlink`: выбор канала кнопкой и подтверждение отправкой его username или публичной ссылки; неверное подтверждение завершает сценарий без отключения.
- Ручной режим присылает владельцу превью с кнопками Approve/Reject/Edit. Одобренный черновик отправляется в канал; в авто-режиме публикация ставится в очередь сразу после генерации.
- `worker/main.py`: ARQ-воркер. Collector запускается каждые 30 секунд, генератор — со сдвигом на 15 секунд относительно collector, TTL-очистка — раз в час. Worker также исполняет задачу публикации.
- `parsers/lenta_dev.py`: асинхронный парсер Lenta с HTTP-таймаутом 15 секунд.
- `split/dev.py`: сбор новостей через Lenta и **наивная кластеризация — одна новость на один кластер**.
- `gen/` и `llm/mock.py`: генерация постов с локальной детерминированной заглушкой, без обращения к LLM API.
- `worker/publishing.py`: отправка одобренных постов, обработка повторного запуска и ошибок Telegram; при недоступности прав канал приостанавливается.
- `db/models.py`, `db/repos.py`: SQLAlchemy-модели схемы v3.1 и операции доступа к БД. Репозитории не коммитят; транзакциями управляет вызывающий код.
- `alembic/env.py`: асинхронное подключение Alembic к MySQL через DSN из `config.settings`.

### Ограничения прототипа

- Боевой Split, сбор из нескольких источников и кластеризация через DeepSeek пока не реализованы.
- Боевой DeepSeek-клиент, retry/circuit breaker, Telegram-пресеты и источник `news_tbd` пока отсутствуют.
- `USE_STUBS=1` включает `MockLLMClient`; при `USE_STUBS=0` worker пока не запускается и выдаёт `NotImplementedError`.
- Если у владельца подключено несколько каналов, `/list` и `/unlink` работают со всеми. Текущие `/settings` и `/status` используют первый канал владельца по `id`.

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

### Работа с ботом

1. Отправьте `/start`, чтобы увидеть описание и список команд.
2. Отправьте `/connect`. Добавьте указанного бота администратором канала с правом публикации сообщений, затем отправьте `@username` публичного канала или ссылку `https://t.me/username`.
3. Выберите темы, интервалы сбора/генерации и режим публикации.
4. В режиме **manual** бот присылает черновики с кнопками Approve, Reject и Edit. В режиме **auto** посты сразу после генерации ставятся в очередь публикации.

Основные команды:

- `/connect` — подключить канал и пройти первичную настройку.
- `/settings` — изменить настройки канала.
- `/status` — посмотреть настройки и состояние канала.
- `/list` — вывести все подключённые каналы владельца.
- `/unlink` — выбрать канал, затем подтвердить отключение его username или публичной ссылкой `t.me`. При несовпадении подтверждения отключение не выполняется, сценарий нужно начать заново командой `/unlink`.

Если подключено несколько каналов, `/list` и `/unlink` охватывают все каналы. В текущей версии `/settings` и `/status` обращаются к первому каналу владельца по `id`.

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
