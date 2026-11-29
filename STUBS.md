# Реестр заглушек

| Файл-заглушка | Чем заменяет | Кто | Зона ответственности |
|---|---|---|---|
| `parsers/lenta_dev.py` | `parsers/lenta.py` (aiohttp, ретраи, NewsItem) | Миша | Парсеры |
| `split/collect_stub.py` | `split/collect.py` (параллельный сбор+дедуп) | Миша | Разделение |
| `split/cluster_stub.py` | `split/cluster.py` (DS strict JSON+repair+fallback) | Миша | Разделение |
| `llm/mock.py` | `llm/deepseek.py` (retry×3, 429/402, breaker) | Миша | Транспорт |
| `prompts/*_v0.yaml` | боевые промпты v1 | Александр | Промпты |

## Правила замены

- Заглушка должна быть 1-в-1 совместима по интерфейсу из `contracts/`.
- Замена происходит отдельным коммитом с упоминанием соответствующего интерфейса.
