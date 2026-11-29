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

Укажите настоящий `BOT_TOKEN`. Проверьте DSN:

```dotenv
MYSQL_DSN=mysql+aiomysql://tgai:tgai@localhost:3306/tgai
REDIS_URL=redis://localhost:6379/0
```

`BOT_TOKEN` обязателен при загрузке `config.settings`, в том числе при запуске Alembic и DB-скриптов. Не коммитьте `.env` и не вставляйте секреты в `config.py`.

## 3. Запустить инфраструктуру

Запустите Docker Desktop и дождитесь запуска Linux Engine. Затем выполните:

```powershell
docker compose up -d
docker compose ps
```

Дождитесь, пока MySQL и Redis будут healthy. MySQL нужен боту и воркеру; Redis используется ARQ-воркером.

## 4. Создать схему и начальные данные

Примените миграции и заполните таблицы источников и тем:

```powershell
alembic upgrade head
python -m scripts.seed_data
```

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

Откройте Telegram и отправьте боту `/start`. В текущем скелете День 1 — единственная реализованная команда.

## 6. (Опционально) Запустить воркер

Откройте второй PowerShell в `E:\TgAI`, активируйте то же окружение и запустите:

```powershell
conda activate tgai
arq worker.main.WorkerSettings
```

Воркер при старте запускает collector tick, затем проверяет темы каждые 30 секунд и выполняет TTL-очистку раз в час. Сейчас он использует `DevSplit`: Lenta-парсер и наивную схему «одна новость — один кластер».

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
