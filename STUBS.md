# Реестр заглушек

| Файл | Роль | Чем заменяет | Кто |
|---|---|---|---|
| `parsers/lenta.py` | production-парсер Lenta (async aiohttp, `type=1`, ретраи, пагинация) | — | Роман |
| `parsers/fallback_lenta_legacy.py` | fallback-заглушка (бывший `lenta_dev.py`) | `parsers/lenta.py` | Миша |
| `parsers/legacy_LentaRu.py` | исходный legacy-парсер (requests/pandas, не подключается) | — | Роман |
| `split/dev.py` | `DevSplit`: наивная кластеризация (одна новость — один кластер) | production-split (DS strict JSON) | Миша |
| `llm/mock.py` | `MockLLMClient` | `llm/deepseek.py` (retry×3, 429/402, breaker) | Миша |
| `prompts/*_v0.yaml` | черновые промпты | боевые промпты v1 | Александр |

## Правила замены

- Заглушка должна быть 1-в-1 совместима по интерфейсу из `contracts/` (`Split`, `LLMClient`, `NewsParser`).
- Замена происходит отдельным коммитом с упоминанием соответствующего интерфейса.
- Новый источник подключается через `parsers/registry.py` (`PARSERS`) + маппинги `source_topic_rubrics`.
