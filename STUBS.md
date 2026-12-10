# Реестр заглушек

| Файл | Роль | Чем заменяет | Кто |
|---|---|---|---|
| `parsers/lenta.py` | production-парсер Lenta.ru (async aiohttp, `type=1`, ретраи, пагинация) | — | Роман |
| `parsers/rbc.py` | production-парсер РБК (поиск и обогащение текстом статьи) | — | Роман |
| `parsers/fallback_lenta_legacy.py` | fallback-заглушка (бывший `lenta_dev.py`) | `parsers/lenta.py` | Миша |
| `parsers/legacy_LentaRu.py` | исходный legacy-парсер (requests/pandas, не подключается) | — | Роман |
| `split/dev.py` | Базовый сборщик; упрощённый cluster «одна новость — одна группа» не используется production Worker | `split/grouping.py` переопределяет cluster | Роман |
| `split/grouping.py` | production-группировка по заголовку/snippet, полная и инкрементальная | — | Роман |
| `tests/fakes.py` | `MockLLMClient` для тестов; runtime-переключателя на mock нет | `llm/deepseek.py` в production | Роман |
| `llm/deepseek.py` | клиент DeepSeek: JSON mode, ретраи 429/5xx, 402 | circuit breaker — следующий этап | Роман |
| `prompts/generate_post_v1.yaml` | боевой промпт генерации по группе и источникам | — | Александр |
| `prompts/stylize_v1.yaml` | заготовка промпта ручной стилизации; финальный текст — за Александром | — | Александр |
| `prompts/generate_post_v0.yaml` | старый промпт для обратной совместимости | v1 | Александр |

## Правила замены

- Заглушка должна быть 1-в-1 совместима по интерфейсу из `contracts/` (`Split`, `LLMClient`, `NewsParser`).
- Замена происходит отдельным коммитом с упоминанием соответствующего интерфейса.
- Новый источник подключается через `parsers/registry.py` (`PARSERS`) + маппинги `source_topic_rubrics`.
- Splitter — наш компонент; Миша отвечает только за парсеры источников.
- Следующие источники: Telegram-пресет и `news_tbd`.
