# Реестр ключей Redis

Единый источник имён — `redis_keys.py` (константы и функции). Ключи, которых нет
в этом модуле, использовать нельзя.

| Ключ | Тип | Назначение | Владелец | Статус |
|---|---|---|---|---|
| `lock:channel:{channel_id}` | string, TTL 120s | redis-lock цикла генерации на канал | Роман | планируется (Фаза 2) |
| `fetch:{source}:{topic}` | string, TTL = floor источника | пол частоты парсинга | Миша | планируется (парсеры) |
| `ds:breaker` | string, TTL 900s | circuit breaker DeepSeek (402) | Миша | планируется (LLM-транспорт) |
| `fsm:*` | hash | aiogram FSM (черновики) | Роман | используется ботом |

Формат ключей:

- `channel_lock(123)` → `lock:channel:123`
- `source_fetch_floor("lenta", "russia")` → `fetch:lenta:russia`
- `fsm_key(chat_id, user_id)` → `fsm:<chat_id>:<user_id>`
