# Iteration plan — NewsShifter

Обновлено: 2026-12-11. Финальный технический этап перед UI/UX.

## Выполнено

- [x] Источники как сущность: `sources`, `telegram_sources`, `channel_sources`,
  `sources.poll_interval_sec`, реестр парсеров.
- [x] Глобальный пул `news_items`: сбор по источникам, `lock:source`,
  дедупликация `news_seen` по `(source_id, external_id)`.
- [x] Глобальная группировка: окно 12 часов, лексические кандидаты, до 60 новых
  новостей и до 40 групп, `fingerprint` от `external_id`, `event_history`.
- [x] Кастомные темы канала, broad-метки сайтов, лимит 10 тем, версии и
  строгость.
- [x] LLM-роутинг `routing_v1`, `grouped_news_custom_topics`,
  `lock:routing`, отдельный ключ `DEEPSEEK_ROUTER_API_KEY`.
- [x] Видимость событий по источникам, проекция источников/заголовка,
  `consumption_journal` на 30 дней.
- [x] Ручная стилизация без синтетической группы, `original_text`, повтор от
  оригинала и возврат текста.
- [x] Надёжность: fail-fast polling, очередь по видимым событиям, таймзона
  канала, защита автопубликации от голых ссылок и пустых ответов.
- [x] Метрики канала и `llm_usage`.
- [x] Сквозные интеграционные тесты, чистая цепочка миграций, актуализация
  README/контрактов/Redis-реестра/диаграмм.

## Ключи DeepSeek

- `DEEPSEEK_GROUPER_API_KEY` — группировка новостей.
- `DEEPSEEK_GENERATOR_API_KEY` — генерация постов и ручная стилизация.
- `DEEPSEEK_ROUTER_API_KEY` — LLM-роутинг кастомных тем.
- Fallback для каждой роли: legacy `DEEPSEEK_API_KEY`; общие
  `DEEPSEEK_BASE_URL` и `DEEPSEEK_MODEL` используются, если у роли не заданы
  свои `*_BASE_URL`/`*_MODEL`.

- [x] Темы-шаблоны: 8 YAML-профилей, добавление одной кнопкой без LLM,
  `custom_topics.template_code`, шаблоны сверх лимита 10 своих тем.
- [x] Живой Telegram: session в `session_data`, smoke-скрипт, общий FloodWait-gate,
  инкрементальный курсор и экран «Источники» с live-превью и удалением.

## Осталось

- [ ] UI/UX-итерация: управление кастомными темами и карточка темы в боте.
- [ ] UI/UX: просмотр метрик темы и расхода LLM в карточках.
- [ ] UI/UX: настройка `channels.timezone` из интерфейса.
- [ ] Живая проверка Telegram-источников и роутинга на реальных данных.
- [ ] Circuit breaker и расширенная обработка инцидентов DeepSeek.
