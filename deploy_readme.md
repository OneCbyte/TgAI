# Запуск TgAI локально (Windows / PowerShell)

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
USE_STUBS=1
OPERATOR_CHAT_ID=
```

`BOT_TOKEN` обязателен при загрузке `config.settings`, в том числе при запуске Alembic и DB-скриптов. Не коммитьте `.env` и не вставляйте секреты в `config.py`. `OPERATOR_CHAT_ID` (необязательно) — chat_id оператора: бот шлёт туда сообщение о запуске, а воркер — инциденты генерации и зависших публикаций. `USE_STUBS=0` включает `DeepSeekClient` и `GroupingSplitter`; для этого нужен `DEEPSEEK_API_KEY`.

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

Текущая голова миграций: `8c4d1e2f9a70`.

`seed_data` идемпотентен: создаёт 3 источника, 13 тем (9 рубрик Lenta + «Все рубрики» + алиасы `security`/`economy`/`tech`) и 10 маппингов `source_topic_rubrics` (Lenta `bloc` 0–9). Новые топики и источники подключаются функциями `db.repos.create_topic` и `upsert_source_topic`.

Для проверки сбора воркером создайте тестового клиента, канал и подписки:

```powershell
python -m scripts.seed_test_channel
```

Сид можно запускать повторно; тестовый канал будет найден по `tg_channel_id`.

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

Воркер запускает сбор при старте и далее каждые 30 секунд; генератор каналов проверяется в секунды 15 и 45; TTL-очистка выполняется раз в час; восстановление зависших публикаций (`sending` старше 15 минут) — каждые 5 минут. На канал действует Redis-lock, чтобы цикл генерации не выполнялся параллельно. Тихие часы учитываются в генерации по часовому поясу владельца (`clients.timezone`).

При `USE_STUBS=1` для сбора используется `DevSplit` с `LentaParser` (async, `type=1`, ретраи, пагинация) и fallback-схемой «одна новость — одна `grouped_news`». При создании группы источник копируется в `grouped_news_sources` (`title`, `body`, `url`).

При `USE_STUBS=0` используется `GroupingSplitter`: группировка по заголовку и `snippet` через DeepSeek, полная и инкрементальная. Для существующих групп передаются заголовки за 24 часа; новые источники добавляются в `grouped_news_sources`.

Генерация использует настройки `/length`, `/style`, `/emotions` и одну `grouped_news` со всеми источниками: `topic`, `grouped_news.title`, `source_name`, `source_title`, полный `body` с лимитами 8 000/32 000 символов. При `USE_STUBS=1` работает `MockLLMClient`, при `USE_STUBS=0` — DeepSeek. Публикация — отдельная ARQ-задача с кэшем `image_cache` (URL → `tg_file_id`).

### Команды и сценарии в Telegram

- `/start` — описание бота и список команд.
- `/connect` — подключить публичный канал, затем настроить темы, интервалы, режим и тихие часы. У бота должны быть права администратора и публикации.
- `/list` — показать доступные каналы, роли и выбрать активный канал. Активный выбор хранится отдельно для каждого пользователя в `client_preferences.active_channel_id`.
- `/settings` — изменить настройки активного канала (владелец).
- `/length` — длина поста: короткий (<400), средний (<800), длинный (<1600) или свой размер (владелец).
- `/style` — оформление: новостной, выжимка, смешанный или свой system-промпт (владелец).
- `/emotions` — эмоциональный тон: нейтрально, агрессивно, меланхолично, весело или свой промпт (владелец).
- `/status` — посмотреть состояние активного канала.
- `/new_post` — создать ручной черновик для согласования.
- `/notifications` — посмотреть и переключить личные уведомления о согласованиях и публикациях.
- `/invite` — создать одноразовую ссылку для администратора (владелец). Приглашённый открывает ссылку и запускает `/start`.
- `/members` — список участников активного канала (владелец).
- `/kick` — удалить администратора из активного канала (владелец).
- `/sleep` — включить/выключить режим сна канала.
- `/unlink` — выбрать канал: владелец отключает его, администратор выходит. Для публичного канала нужно подтвердить действие отправкой username (`@name`) или публичной ссылки `t.me`.

В `/settings` после тихих часов есть переключатель `show_source_links` (`⬜ Пусто` / `✅ Галочка`). Если включён, внизу поста появляется ссылка на источник: один — кликабельный, несколько — первый источник + `и ещё N`. Настройка применяется к новым черновикам; `drafts.source_links` хранит снимок источников.

Роль хранится отдельно для каждого членства (`channel_members.role`): `owner` управляет настройками и участниками, `admin` создаёт и согласует черновики. Владелец создаёт одноразовую ссылку командой `/invite`; приглашённый открывает её и нажимает `/start`, после чего получает роль `admin`. Команды управления каналом применяются к активному каналу пользователя.

В режиме `manual` участники с `notify_approvals=1` получают превью с кнопками Approve/Reject/Edit. В режиме `auto` пост после генерации ставится в очередь публикации. После публикации ручного поста уведомление всегда получает его автор, а также участники с `notify_publications=1`; для `generated`-постов уведомляются только участники с этим флагом. `/notifications` показывает и переключает оба личных флага текущего участника (команда доступна ролям `owner` и `admin`). Значения хранятся в `channel_members`; `channel_settings.notify_publications` задаёт только дефолт для новых участников.

Лимит ожидающих черновиков задаётся настройкой канала (по умолчанию 50) и является общим: учитываются все черновики всех авторов и администраторов этого канала.

Контент-настройки (`post_length`, `post_style`, `post_emotion` и кастомные промпты) применяются только к активному каналу. Стандартные пресеты удалить нельзя; кнопка «Удалить свой …» появляется только при сохранённом кастомном значении и сбрасывает его на дефолт (`medium`/`news`/`neutral`).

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

Тесты не ходят в реальный Telegram/Lenta: сеть и бот замоканы (`AsyncMock`). Последний полный прогон — **154 passed**.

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
SHOW COLUMNS FROM channel_settings LIKE 'show_source_links';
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

## Что ещё не реализовано

- Telegram-пресет и `news_tbd`.
- Circuit breaker и расширенная обработка инцидентов DeepSeek.
