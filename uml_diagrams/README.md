# UML-диаграммы NewsShifter

Набор актуализирован по текущему коду (`dev_revork`, 10.12.2026):
aiogram-бот, ARQ-worker, MySQL 8.0, Redis, Lenta.ru, РБК и DeepSeek.
Каждый `.txt` — самостоятельный PlantUML-файл. Сводные Mermaid-версии размещены
в [`mermaid/`](mermaid/README.md): по одной диаграмме C4 (`c4.mmd`), ERD (`erd.mmd`)
и sequence (`sequence.mmd`).

## Как смотреть

- VS Code: расширение **PlantUML** → `Alt+D`.
- CLI: `java -jar plantuml.jar -charset UTF-8 -tpng uml_diagrams/*.txt`.
- Или откройте `.txt` в PlantUML-совместимом редакторе.

## Состав

### C4

| Файл | Что показывает |
|---|---|
| `NewsShifter uml c4 context level.txt` | Люди, система, Telegram, Lenta, РБК, DeepSeek |
| `NewsShifter uml c4 container level.txt` | Runtime-ядро: бот, Worker, MySQL, Redis |
| `NewsShifter uml c4 integrations.txt` | Lenta/РБК/DeepSeek, CLI, оператор и рассылки |

### ERD (5 частей)

| Файл | Таблицы |
|---|---|
| `NewsShifter ERD 1 users and channels.txt` | `clients`, `client_preferences`, `channels`, `channel_members`, `channel_invites` |
| `NewsShifter ERD 2 settings and scheduler.txt` | `channel_settings`, `prompt_blocks`, `jobs` + контекст каналов/клиентов |
| `NewsShifter ERD 3 collection.txt` | `sources`, `topics`, `source_topic_rubrics`, `channel_topics`, `news_items`, `news_seen`, `image_cache` |
| `NewsShifter ERD 4 grouping.txt` | `grouped_news`, `grouped_news_sources`, `grouped_news_topics`, `event_history`, `custom_topics`, `grouped_news_custom_topics`, `consumption_journal` |
| `NewsShifter ERD 5 drafts and publishing.txt` | `drafts`, `draft_previews`, `publications`, `notification_log`, `consumption_journal`, `llm_usage` |

### Sequence

| Файл | Сценарий |
|---|---|
| `NewsShifter seq 00 overview.txt` | Обзор всего потока и ссылки на детали |
| `NewsShifter seq 01 onboarding.txt` | `/start`, `/connect`, проверка прав, первый выбор рубрик |
| `NewsShifter seq 02 settings schedule.txt` | Настройки: рубрики, расписание, тихие часы, ссылки, режим публикации |
| `NewsShifter seq 02b settings content and status.txt` | Длина поста, `/status`, «Сгенерировать сейчас» |
| `NewsShifter seq 03 prompts.txt` | `/structure`, `/persona`, `/emotions`, свои блоки, системный промпт |
| `NewsShifter seq 04 channels and members.txt` | `/list`, карточка канала, `/members`, `/kick` |
| `NewsShifter seq 04b invites and notifications.txt` | `/invite`, deep-link, личные уведомления |
| `NewsShifter seq 05 unlink.txt` | `/unlink` для owner и admin, `detach_channel` |
| `NewsShifter seq 05b rights.txt` | `my_chat_member`, потеря прав, `/recheck` |
| `NewsShifter seq 06 collect and dedup.txt` | Cron-сбор, Lenta/РБК, `news_seen`, TTL, sleep throttle |
| `NewsShifter seq 07 grouping.txt` | Полная и инкрементальная группировка, валидация JSON, снимки источников |
| `NewsShifter seq 08 generation selection.txt` | Выбор канала, locks, sleep/quiet/pending, FIFO-выбор групп |
| `NewsShifter seq 08b generation drafts and previews.txt` | DeepSeek, `drafts`, `consumption_journal`, превью, ошибки |
| `NewsShifter seq 09 manual post.txt` | `/new_post`, сбор текста/фото, лимит черновиков |
| `NewsShifter seq 09b stylize.txt` | Ручная стилизация без группы: in-memory источник, `original_text`, тот же `draft` |
| `NewsShifter seq 10 review approve reject.txt` | Approve/Reject через CAS и удаление превью |
| `NewsShifter seq 10b edit and retry.txt` | Edit, обновление версии, повтор публикации |
| `NewsShifter seq 11 publishing success.txt` | Публикация, изображения, source_links, уведомления |
| `NewsShifter seq 11b publishing errors.txt` | 400/403, потеря прав, stale-sending, retry |
| `NewsShifter seq 12 sleep and quiet.txt` | `/sleep`, тихие часы, что продолжает работать |
| `NewsShifter seq 13 cleanup and retention.txt` | TTL, удаление групп без архива, очистка черновиков и публикаций |
| `NewsShifter seq 14 notifications and broadcast.txt` | Запуск, runtime guard, уведомления, `scripts/notify.py` |

## Что важно в текущей модели

- Владелец канала — запись `channel_members.role='owner'`.
  `channels.created_by_client_id` — только аудит, прав не даёт.
- После группировки исходные `news_items` удаляются, а тексты/ссылки/картинки
  сохраняются снимком в `grouped_news_sources`.
- `consumption_journal` хранит, какие события канал уже получил; журнал
  переживает удаление группы.
- Просроченные группы удаляются без архивного буфера.
- Публикацию в Telegram выполняет Worker, а не бот.
- Ручная стилизация выполняется в процессе бота и всегда идёт в DeepSeek,
  без `MockLLMClient`.
- В production MySQL и Redis не публикуются наружу.
  Локальный DBeaver-доступ — только через `docker-compose.prod.local.yml`
  на `127.0.0.1:3307`.

## Совместимость старых имён

Старые имена (`NewsShifter ERD.txt`, `Happy path sequence`, `Other cases sequence`,
`Source links sequence`, `Sleep lifecycle`, `Grouping full/incremental`,
`Generator data flow`) оставлены как короткие PlantUML-заглушки. Они не содержат
устаревшей схемы, а указывают на актуальные файлы выше. Это сохраняет ссылки
из корневого `README.md`, который в рамках этой задачи не менялся.
