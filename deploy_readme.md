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
USE_STUBS=1
```

`BOT_TOKEN` обязателен при загрузке `config.settings`, в том числе при запуске Alembic и DB-скриптов. Не коммитьте `.env` и не вставляйте секреты в `config.py`. Боевой DeepSeek-клиент пока не подключён: `USE_STUBS=0` приведёт к `NotImplementedError` при старте worker.

## 3. Запустить инфраструктуру

Запустите Docker Desktop и дождитесь запуска Linux Engine. Затем выполните:

```powershell
docker compose up -d
docker compose ps
```

Дождитесь, пока MySQL и Redis будут healthy. MySQL нужен боту и воркеру; Redis используется ARQ-воркером.

## 4. Создать схему и начальные данные

Примените миграции и заполните источники, темы и маппинги рубрик:

```powershell
alembic upgrade head
python -m scripts.seed_data
```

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

Откройте Telegram и отправьте боту `/start`: он покажет описание и полный список команд. Для подключения каждого публичного канала отдельно используйте `/connect`: добавьте бота администратором с правом публикации, отправьте `@username` канала или ссылку `https://t.me/username`, затем выберите темы, интервалы и режим. Подключённый канал сразу становится активным для вашей учётной записи; чтобы переключиться между каналами, используйте `/list`. Активный выбор хранится в `client_preferences.active_channel_id` отдельно для каждого пользователя.

## 6. Запустить воркер (для сбора новостей и публикации)

Откройте второй PowerShell в `E:\TgAI`, активируйте то же окружение и запустите:

```powershell
conda activate tgai
arq worker.main.WorkerSettings
```

Воркер запускает сбор при старте и далее каждые 30 секунд; генератор каналов проверяется в секунды 15 и 45; TTL-очистка выполняется раз в час. Для сбора используется `DevSplit` с Lenta-парсером и наивной схемой «одна новость — один кластер». Генерация постов работает через локальный `MockLLMClient`, а публикация выполняется отдельной ARQ-задачей.

### Команды и сценарии в Telegram

- `/start` — описание бота и список команд.
- `/connect` — подключить публичный канал, затем настроить темы, интервалы и режим. У бота должны быть права администратора и публикации.
- `/list` — показать доступные каналы, роли и выбрать активный канал. Активный выбор хранится отдельно для каждого пользователя в `client_preferences.active_channel_id`.
- `/settings` — изменить настройки активного канала (владелец).
- `/status` — посмотреть состояние активного канала.
- `/new_post` — создать ручной черновик для согласования.
- `/notifications` — посмотреть и переключить личные уведомления о согласованиях и публикациях.
- `/invite` — создать одноразовую ссылку для администратора (владелец). Приглашённый открывает ссылку и запускает `/start`.
- `/members` — список участников активного канала (владелец).
- `/unlink` — выбрать канал: владелец отключает его, администратор выходит. Для публичного канала нужно подтвердить действие отправкой username (`@name`) или публичной ссылки `t.me`.

Роль хранится отдельно для каждого членства (`channel_members.role`): `owner` управляет настройками и участниками, `admin` создаёт и согласует черновики. Владелец создаёт одноразовую ссылку командой `/invite`; приглашённый открывает её и нажимает `/start`, после чего получает роль `admin`. Команды управления каналом применяются к активному каналу пользователя.

В режиме `manual` участники с `notify_approvals=1` получают превью с кнопками Approve/Reject/Edit. В режиме `auto` пост после генерации ставится в очередь публикации. После публикации ручного поста уведомление всегда получает его автор, а также участники с `notify_publications=1`; для `generated`-постов уведомляются только участники с этим флагом. `/notifications` показывает и переключает оба личных флага текущего участника (команда доступна ролям `owner` и `admin`). Значения хранятся в `channel_members`; `channel_settings.notify_publications` задаёт только дефолт для новых участников.

Лимит ожидающих черновиков задаётся настройкой канала и является общим: учитываются все черновики всех авторов и администраторов этого канала.

Чтобы проверить один цикл сбора без ARQ:

```powershell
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
- `tests/test_repos.py` очищает таблицы приложения перед тестами — запускайте её только против локальной тестовой БД.
- Для DB-команд и миграций также требуется корректный `.env`, поскольку они импортируют `config.settings`.

## Управление MySQL и проверка регистрации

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
docker exec tgai-mysql mysql -utgai -ptgai tgai -e "SELECT id, tg_user_id, tg_chat_id, username, first_name, created_at, updated_at FROM clients ORDER BY updated_at DESC LIMIT 10;"
```
