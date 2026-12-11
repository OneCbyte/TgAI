# UML-диаграммы NewsShifter

Канонический формат — **PlantUML** (`.txt`). Набор актуализирован по текущему
коду (`dev_revork`, 10.12.2026): aiogram-бот, ARQ-worker, TG-parser на Telethon,
MySQL 8.0, Redis, Lenta.ru, РБК и DeepSeek.

В корне лежат только актуальные исходники: одна обзорная ERD, пять доменных ERD,
три C4-схемы и ключевые sequence-сценарии. Устаревшие схемы и Mermaid-дубли
перенесены в [`_archive/`](_archive/) и не являются источником правды.
Рендеренные `.png/.svg/.jpg` в git не коммитятся — они перечислены в `.gitignore`.

## Как смотреть и рендерить

- VS Code: расширение **PlantUML** → `Alt+D`.
- CLI из корня проекта:

```powershell
java -jar plantuml.jar -charset UTF-8 -tpng "uml_diagrams/*.txt"
```

- Без установленного PlantUML откройте `.txt` в PlantUML-совместимом редакторе.
- Для больших ERD используется `!pragma layout smetana`.

## ERD: обзор + 5 доменов (31 таблица)

Обзорная ERD содержит **все 31 таблицу только как боксы со связями**, без колонок.
Доменные ERD содержат полные колонки, типы, PK/UK/FK и ключевые индексы.
Сумма доменов: 5 + 5 + 6 + 8 + 7 = **31**, без пропусков и повторов.

| Файл | Домен | Таблицы |
|---|---|---|
| `NewsShifter ERD 0 overview.txt` | Обзор | все 31 таблица, только связи |
| `NewsShifter ERD 1 users and channels.txt` | Пользователи и каналы | `clients`, `client_preferences`, `channels`, `channel_members`, `channel_invites` |
| `NewsShifter ERD 2 settings and scheduler.txt` | Настройки, промпты, темы, задания | `channel_settings`, `prompt_blocks`, `topics`, `channel_topics`, `jobs` |
| `NewsShifter ERD 3 collection.txt` | Источники и сбор | `sources`, `telegram_sources`, `channel_sources`, `source_topic_rubrics`, `news_items`, `news_seen` |
| `NewsShifter ERD 4 grouping.txt` | Группировка и кастомные темы | `grouped_news`, `grouped_news_sources`, `grouped_news_topics`, `grouped_news_custom_topics`, `custom_topics`, `custom_topic_topics`, `custom_topic_feedback`, `event_history` |
| `NewsShifter ERD 5 drafts and publishing.txt` | Черновики, публикация, сервис | `drafts`, `draft_previews`, `publications`, `consumption_journal`, `notification_log`, `image_cache`, `llm_usage` |

Сверка набора таблиц с `db.models.Base.metadata.tables` автоматизирована в
`tests/test_schema.py::test_uml_erd_domains_match_models`.

### Ключевые решения схемы

- `channels.timezone` — таймзона канала; при `NULL` fallback на `clients.timezone`.
- `sources.kind` — `site` / `telegram` / `tbd`; `poll_interval_sec` и `config`
  задают сбор, `telegram_sources` хранит Telethon-конфигурацию.
- `channel_sources` — подписка канала на Telegram-источник; один `sources`
  может шариться между каналами.
- `news_items` — глобальный горячий пул, уникальность `(source_id, external_id)`.
- `grouped_news_sources.snippet` — снимок источника; `grouped_news_topics` —
  broad-метки сайтов; `event_history` — append-only история без FK на группу.
- `custom_topics` + `custom_topic_topics` + `grouped_news_custom_topics` —
  кастомные темы и решения LLM-роутинга (`relevance`/`confidence`).
- `consumption_journal` — журнал доставки событий каналу без FK на группу.
- `llm_usage` — минимальный журнал расхода LLM.

## C4

| Файл | Что показывает |
|---|---|
| `NewsShifter uml c4 context level.txt` | Люди, система, Telegram, Lenta, РБК, DeepSeek, Telegram-источники |
| `NewsShifter uml c4 container level.txt` | Runtime: бот, Worker, **TG-parser**, MySQL, Redis; глобальный пул и роутинг |
| `NewsShifter uml c4 integrations.txt` | Lenta/РБК/Telegram/DeepSeek, CLI, оператор, рассылки |

## Sequence

| Файл | Сценарий |
|---|---|
| `NewsShifter seq 00 overview.txt` | Обзор глобального потока и ссылки на детали |
| `NewsShifter seq 01 onboarding.txt` | `/start`, `/connect`, проверка прав, первый выбор рубрик |
| `NewsShifter seq 02 settings schedule.txt` | Настройки: рубрики, генерация, тихие часы, ссылки, режим |
| `NewsShifter seq 02b settings content and status.txt` | Длина поста, `/status`, метрики, «Сгенерировать сейчас» |
| `NewsShifter seq 03 prompts.txt` | `/structure`, `/persona`, `/emotions`, свои блоки, системный промпт |
| `NewsShifter seq 04 channels and members.txt` | `/list`, карточка канала, `/members`, `/kick` |
| `NewsShifter seq 04b invites and notifications.txt` | `/invite`, deep-link, личные уведомления |
| `NewsShifter seq 05 unlink.txt` | `/unlink` для owner и admin, `detach_channel` |
| `NewsShifter seq 05b rights.txt` | `my_chat_member`, потеря прав, `/recheck` |
| `NewsShifter seq 06 collect and dedup.txt` | Source-based сбор, `lock:source`, `news_seen`, глобальный пул |
| `NewsShifter seq 07 grouping.txt` | Глобальная группировка, lexical candidates, fingerprint, `event_history` |
| `NewsShifter seq 08 generation selection.txt` | Видимость источников, broad/custom темы, `consumption_journal`, FIFO |
| `NewsShifter seq 08b generation drafts and previews.txt` | DeepSeek, проекция источников, URL/empty guards, превью |
| `NewsShifter seq 09 manual post.txt` | `/new_post`, сбор текста/фото, лимит черновиков |
| `NewsShifter seq 09b stylize.txt` | Стилизация без группы, in-memory источник, `original_text` |
| `NewsShifter seq 10 review approve reject.txt` | Approve/Reject через CAS и удаление превью |
| `NewsShifter seq 10b edit and retry.txt` | Edit, обновление версии, повтор публикации |
| `NewsShifter seq 11 publishing success.txt` | Публикация, изображения, source_links, уведомления |
| `NewsShifter seq 11b publishing errors.txt` | 400/403, потеря прав, stale-sending, retry |
| `NewsShifter seq 12 sleep and quiet.txt` | `/sleep`, тихие часы по `channels.timezone`, что продолжает работать |
| `NewsShifter seq 13 cleanup and retention.txt` | TTL, удаление групп без архива, очистка черновиков |
| `NewsShifter seq 14 notifications and broadcast.txt` | Запуск, fail-fast polling, уведомления, `scripts/notify.py` |

## Важное для текущей модели

- Владелец канала — `channel_members.role='owner'`; `channels.created_by_client_id`
  — только аудит.
- После группировки исходные `news_items` удаляются, снимок остаётся в
  `grouped_news_sources`.
- Видимость события считается по источникам канала; заголовок и `source_links`
  проецируются на разрешённые источники.
- `consumption_journal` и `event_history` не имеют FK на `grouped_news` и
  переживают удаление группы.
- Публикацию в Telegram выполняет Worker, а не бот.
- Ручная стилизация выполняется в процессе бота, не создаёт группу и всегда
  идёт в DeepSeek.
- В production MySQL и Redis не публикуются наружу. Локальный DBeaver-доступ —
  только через `docker-compose.prod.local.yml` на `127.0.0.1:3307`.

## Архив

`_archive/` хранит старые PlantUML-заглушки, activity/class-схемы, Mermaid-дубли
и `bot_technical_stack.xlsx`. Они не удалены, но не входят в канонический набор
и не должны использоваться как источник правды.
