# Реестр Redis-ключей

Здесь перечислены ключи, которыми приложение управляет напрямую. Имена
`lock:channel`, `lock:topic`, `lock:source` и `lock:routing` объявлены в `redis_keys.py`.
Polling lock объявлен отдельно в `bot/polling_lock.py`.

| Ключ | Тип | TTL / обновление | Назначение | Реализация |
|---|---|---|---|---|
| `lock:channel:{channel_id}` | string | 300 сек у Worker; 60 сек при `/clear_queue`, lease продлевается во время выполнения | Не допустить параллельной генерации/очистки очереди одного канала | `redis_keys.py`, `redis_lock.py`, `worker/generation.py`, `bot/handlers_queue.py` |
| `lock:topic:{topic_code}` | string | 600 сек, lease продлевается во время выполнения | Legacy-ключ; в текущем runtime не используется | `redis_keys.py` |
| `lock:source:{source_id}` | string | 600 сек, lease продлевается во время выполнения | Не допустить параллельного сбора одного источника | `redis_keys.py`, `redis_lock.py`, `worker/main.py` |
| `lock:routing` | string | 900 сек, lease продлевается во время выполнения | Не допустить параллельного запуска LLM-роутинга тем | `redis_keys.py`, `redis_lock.py`, `routing/service.py`, `worker/main.py` |
| `lock:bot:polling` | string | 60 сек, продление каждые 20 сек | Не допустить одновременный polling нескольких экземпляров бота | `bot/polling_lock.py` |

ARQ управляет собственными ключами очереди и расписания; aiogram `RedisStorage`
управляет ключами FSM. Эти пространства имён принадлежат библиотекам и не
являются ключами прикладного реестра `redis_keys.py`.

В текущем runtime нет прикладных ключей `fetch:{source}:{topic}` или
`ds:breaker`; circuit breaker для DeepSeek не реализован.

Dev и production используют отдельные Redis DB: проверяйте `REDIS_URL` и
`EXPECTED_REDIS_DB` по шаблону `.env.example`. Production guard завершает запуск,
если номер базы не совпадает с ожидаемым.
