# Реестр ключей Redis

| Ключ | Тип | Назначение | Владелец |
|---|---|---|---|
| `lock:channel:{channel_id}` | string, TTL 120s | redis-lock цикла генерации на канал | Роман |
| `fetch:{source}:{topic}` | string, TTL = floor источника | пол частоты парсинга | Миша |
| `ds:breaker` | string, TTL 900s | circuit breaker DeepSeek (402) | Миша |
| `fsm:*` | hash | aiogram FSM (редактирование черновика) | Роман |
