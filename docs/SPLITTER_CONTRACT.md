# Контракт сплиттера/группировщика новостей

**Версия:** 1.2<br>
**Дата:** 2026-12-01<br>
**Адресат:** Александр<br>
**Реализация:** `split/grouping.py` (`GroupingSplitter`)<br>
**Статус:** стабильный контракт; изменения только через новую версию

## 1. Назначение

Группировщик получает пачку новых новостей одного топика и раскладывает их
по смысловым группам. Одна группа — одно событие. В одной группе могут быть
новости из разных источников.

Контракт описывает:

- что группировщик передаёт в LLM;
- какой JSON обязана вернуть LLM;
- что считается валидным ответом;
- как результат сохраняется в БД;
- какие ограничения и ошибки нужно учитывать;
- что можно менять в промпте, а что нельзя;
- какие изменения совместимы в следующем треке.

Контракт **не описывает** генерацию постов, выбор стиля/эмоций и
конструкторы промптов. Это отдельный трек.

## 2. Границы ответственности

| Сторона | Отвечает за |
|---|---|
| Александр | Текст system-промпта, критерии группировки, качество заголовков групп |
| Мы | Парсеры, ID новостей, БД, валидация JSON, транзакции, ретраи, сохранение |
| LLM | Только группировка и заголовок группы; никаких фактов, оценок и достоверности |

Александр может менять формулировки промпта, но **не может менять JSON-схему
ответа** без новой версии контракта.

## 3. Поток данных

```text
Lenta/parser
    -> news_items (status='new')
    -> GroupingSplitter.cluster()
        -> триггер: 20 новых ИЛИ 10 минут ожидания
        -> SELECT новых news_items (до 60, самые старые первыми)
        -> SELECT свежих grouped_news за 12 часов (до 20)
        -> LLM: system + JSON payload
        -> validate_group_response()
        -> grouped_news + grouped_news_sources (body + image_urls)
        -> DELETE исходных news_items
        -> news_seen хранит дедупликацию 72 часа
```

`collect(source_id)` — отдельный шаг, который только наполняет `news_items`.
Группировщик не вызывает парсеры в `cluster()`. После успешной группировки
исходные `news_items` удаляются в той же транзакции; при ошибке транзакция
откатывается, и новости остаются `status='new'`.

## 4. Публичный Python-интерфейс

Контракт интерфейса — `contracts/interfaces.py`:

```python
class Split(Protocol):
    async def collect(self, source_id: int) -> int: ...
    async def cluster(self) -> int: ...
```

Текущая production-реализация:

```python
splitter = GroupingSplitter(
    session_factory,
    llm_client,
    max_items=60,
    existing_limit=20,
)
created_or_updated = await splitter.cluster()
```

### Важно про возвращаемое значение

`GroupingSplitter.cluster()` возвращает **число обработанных групп**:
новых и продолженных существующих. Это не число новостей и не число
созданных строк в БД.

`collect(source_id)` возвращает число новых `news_items`, добавленных
в глобальный пул. Повторно уже обработанная новость не вставляется:
её `(source_id, external_id)` остаётся в `news_seen` до 72 часов.

Production Worker всегда создаёт `GroupingSplitter` и использует DeepSeek для группировки.
`GroupingSplitter` наследует сбор новостей у `DevSplit` и переопределяет `cluster()`.
Упрощённый `DevSplit.cluster()` («одна новость = одна группа») остаётся fallback/test
реализацией, но в production runtime-переключателя на неё нет.

### LLM-клиент

Группировщик работает через протокол `LLMClient`:

```python
async def chat(
    self,
    messages: list[dict],
    *,
    json_mode: bool = False,
    timeout: float = 30,
) -> str: ...
```

Для группировки вызывается:

```python
await llm_client.chat(messages, json_mode=True, timeout=60)
```

То есть ответ должен быть JSON-объектом, а не текстом с рассуждениями.

## 5. Входные данные

### 5.1. Глобальный пул

После перехода на глобальный пул `topic_code` больше не передаётся в LLM:
один вызов обрабатывает новости всех тем. Тема не входит и в fingerprint.

### 5.2. Новые новости

На вход группировщик берёт до **60** `news_items` со `status='new'`,
отсортированных по `fetched_at ASC, id ASC` (сначала самые старые).

В LLM по каждой новости уходят только эти поля:

| Поле | Тип | Источник | Комментарий |
|---|---|---|---|
| `news_item_id` | integer | `news_items.id` | DB ID, не `external_id` |
| `source_name` | string | `sources.display_name` / `code` | Например, `Lenta.ru` |
| `title` | string | `news_items.title` | Заголовок источника |
| `snippet` | string | `news_items.snippet` | До 1000 символов; если пусто — `body[:300]` |
| `published_at` | string/null | `news_items.published_at` | ISO 8601, обычно без timezone |

В LLM **не уходят** `body`, `url`, `source_id`, изображения и сырые
`external_id`. Если для качества группировки понадобится `body`, это будет
аддитивным изменением контракта.

### 5.3. Существующие группы

Для инкрементальной группировки передаются до **20** групп:

- `grouped_news.status = 'fresh'`;
- созданы за последние **12 часов**;
- отсортированы по `created_at DESC`.

В LLM уходят только:

| Поле | Тип | Комментарий |
|---|---|---|
| `grouped_news_id` | integer | DB ID существующей группы |
| `title` | string | Заголовок существующей группы |

Полные источники существующих групп в LLM не передаются.

### 5.4. Полный пример запроса

Файл: [`docs/examples/grouping/request.json`](examples/grouping/request.json)

```json
{
  "existing_groups": [
    {
      "grouped_news_id": 486,
      "title": "ЦБ повысил ключевую ставку до 17%"
    }
  ],
  "items": [
    {
      "news_item_id": 101,
      "source_name": "Lenta.ru",
      "title": "Центробанк повысил ключевую ставку до 17%",
      "snippet": "Решение принято на заседании совета директоров.",
      "published_at": "2026-11-30T10:15:00"
    },
    {
      "news_item_id": 102,
      "source_name": "РБК",
      "title": "Банк России поднял ключевую ставку до 17%",
      "snippet": "Причина — ускорение инфляции.",
      "published_at": "2026-11-30T10:18:00"
    },
    {
      "news_item_id": 103,
      "source_name": "Lenta.ru",
      "title": "Сборная России выиграла товарищеский матч",
      "snippet": "Матч завершился со счётом 2:0.",
      "published_at": "2026-11-30T10:20:00"
    }
  ]
}
```

## 6. Что получает LLM

Группировщик собирает два сообщения:

```json
[
  {
    "role": "system",
    "content": "Ты группируешь новости по смыслу заголовка. ... Верни только JSON ..."
  },
  {
    "role": "user",
    "content": "{\"existing_groups\": [...], \"items\": [...]}"
  }
]
```

System-текст загружается из
[`prompts/grouping_v1.yaml`](../prompts/grouping_v1.yaml). Он содержит
жёсткие требования:

- группировать по смыслу заголовка;
- не выделять факты и не оценивать достоверность;
- каждая новость — ровно в одной группе;
- одинаковые события из разных источников — в одной группе;
- продолжение существующей группы — через `existing_grouped_news_id`;
- только JSON, без markdown;
- `source_name` — только метаданные, не критерий группировки;
- у существующих групп есть только `grouped_news_id` и `title`;
- `published_at` — вспомогательный сигнал, не причина делить одно событие;
- title новой группы — до 150 символов.

Промпт загружается через `gen.generate.load_prompt("grouping_v1")`;
пользовательское сообщение собирается из шаблона `user` в том же YAML.

Пример контракта промпта:

[`docs/examples/grouping/prompt_example.yaml`](examples/grouping/prompt_example.yaml)

Это **пример для документации**, а рантайм-файл — `prompts/grouping_v1.yaml`.
JSON-контракт ответа от этого не меняется.

## 7. Контракт ответа LLM

Ответ — один JSON-объект:

```json
{
  "groups": [
    {
      "existing_grouped_news_id": null,
      "title": "Короткий заголовок группы",
      "news_item_ids": [101, 102]
    }
  ]
}
```

### 7.1. Поля

| Поле | Обязательно | Тип | Смысл |
|---|---|---|---|
| `groups` | да | array | Непустой список групп |
| `groups[].existing_grouped_news_id` | да, можно `null` | integer/null | ID существующей группы из `existing_groups` |
| `groups[].title` | да | string | Заголовок группы; для новой группы используется в БД |
| `groups[].news_item_ids` | да | array[integer] | DB ID новостей из `items` |

### 7.2. Пример

Файл: [`docs/examples/grouping/response.json`](examples/grouping/response.json)

```json
{
  "groups": [
    {
      "existing_grouped_news_id": 486,
      "title": "ЦБ повысил ключевую ставку до 17%",
      "news_item_ids": [101, 102]
    },
    {
      "existing_grouped_news_id": null,
      "title": "Сборная России выиграла товарищеский матч",
      "news_item_ids": [103]
    }
  ]
}
```

### 7.3. Чего в ответе быть не должно

- `item_indexes` — это legacy-схема `Cluster`, она не используется;
- `clusters` вместо `groups`;
- `external_id`, `url`, `source_name`, `body` внутри группы;
- факты, мнения, оценки достоверности, summary;
- markdown, комментарии, текст до/после JSON;
- пустые группы `news_item_ids: []`;
- ID новостей, которых не было в запросе;
- один `news_item_id` в нескольких группах;
- `existing_grouped_news_id`, которого не было в `existing_groups`.

## 8. Валидация

Валидатор — `validate_group_response()` в `split/grouping.py`.
Ответ проверяется до записи в БД. Если проверка не прошла, **ничего не
сохраняется**.

| Проверка | Результат |
|---|---|
| Ответ — JSON-объект | иначе `GroupingValidationError` |
| `groups` — непустой list | иначе ошибка |
| Каждая группа — object | иначе ошибка |
| `news_item_ids` — непустой list целых чисел | иначе ошибка |
| Все ID существуют среди `items` | иначе ошибка |
| Ни один ID не повторяется | иначе ошибка |
| Все ID из запроса назначены | иначе ошибка |
| `existing_grouped_news_id` — `null` или integer из `existing_groups` | иначе ошибка |
| `existing_grouped_news_id` не повторяется между группами | иначе ошибка |
| `title` — строка или `null` | иначе ошибка |
| `title` новой группы не длиннее 150 символов | иначе ошибка |
| Запрещённые поля группы (`item_indexes`, `clusters`, `facts`, `opinions`, `summary`, `url`, `source_name`, `body`) | иначе ошибка |
| Прочие неизвестные поля группы или верхнего уровня | warning в лог, ответ не отклоняется |
| `title` пустой | validator пропускает; для новой группы будет fallback на заголовок первой новости |

Контракт требует **непустой `title`** для новых групп. Fallback — страховка,
а не нормальный сценарий. Лимит 150 действует только для новых групп:
исторический title существующей группы код не перезаписывает.

### Примеры ошибок

```json
{"groups": []}
```
→ `groups must be a non-empty list`

```json
{"groups": [{"existing_grouped_news_id": null, "title": "A", "news_item_ids": [101, 101]}]}
```
→ `news_item_id 101 is duplicated`

```json
{"groups": [{"existing_grouped_news_id": null, "title": "A", "news_item_ids": [999]}]}
```
→ `unknown news_item_id 999`

```json
{"groups": [{"existing_grouped_news_id": 777, "title": "A", "news_item_ids": [101]}]}
```
→ `unknown existing_grouped_news_id 777`

```json
{"groups": [{"existing_grouped_news_id": null, "title": "A", "news_item_ids": [101]}]}
```
при наличии в запросе ещё и `102` → ошибка «LLM did not assign news_item_ids».

```json
{"groups": [
  {"existing_grouped_news_id": 486, "title": "A", "news_item_ids": [101]},
  {"existing_grouped_news_id": 486, "title": "B", "news_item_ids": [102]}
]}
```
→ `existing_grouped_news_id 486 appears in more than one group`

Новая группа с `title` длиной 151 символ → `title is too long for a new group`.

Запрещённые поля, например `summary` или `facts`, отклоняют ответ:
`forbidden group fields: [...]`. Прочие неизвестные поля не отклоняют ответ,
но пишут warning в лог.

## 9. Что происходит после валидации

### Новая группа

1. Считается fingerprint:
   `sha256("|".join(sorted(external_id)))`.
2. Создаётся `grouped_news` со статусом `fresh`, TTL 12 часов.
3. Заголовок — `title` из ответа; если пустой — заголовок первой новости,
   обрезанный до 150 символов.
4. В `grouped_news_sources` копируются `source_id`, `source_name`,
   `title`, `body`, `url`, `image_urls`, `published_at`, `position`.
5. Исходные `news_items` удаляются; `news_seen` хранит запись ещё 72 часа.

### Существующая группа

1. Используется `existing_grouped_news_id`.
2. Заголовок существующей группы **не меняется**; `title` из ответа
   игнорируется.
3. Новые источники добавляются в `grouped_news_sources` с позицией в конце;
   `expires_at` группы продлевается на 12 часов.
4. Исходные `news_items` удаляются; `news_seen` хранит запись ещё 72 часа.

### Итог

- Одна новость — ровно одна группа.
- Одна группа — одно событие.
- В группе могут быть источники разных изданий.
- `title` для существующей группы не перезаписывает исторический заголовок.

## 10. Ошибки и ретраи

| Ситуация | Поведение |
|---|---|
| LLM вернул невалидный JSON | `GroupingValidationError`, запись не выполняется |
| LLM вернул неизвестный ID | ошибка валидации |
| LLM пропустил новость | ошибка валидации |
| LLM вернул пустой `groups` | ошибка валидации |
| DeepSeek 429/5xx | ретраи клиента (до 3 попыток с backoff) |
| DeepSeek 402 | ошибка без ретрая |
| Ошибка записи в БД | транзакция откатывается |
| Ошибка одного источника | collector ловит исключение, пишет лог, переходит к следующему источнику |

При ошибке валидации `sources.last_parsed_at` не обновляется, поэтому
источник будет повторён в следующем цикле collector. Частично записанных групп
не будет.

## 11. Лимиты

| Параметр | Значение |
|---|---|
| Новостей в одном запросе | до 60 |
| Существующих групп | до 20 |
| Окно существующих групп | 12 часов, `status='fresh'` |
| `snippet` | до 1000 символов в БД; fallback `body[:300]` |
| `title` группы в БД | до 1024 символов |
| `title` новой группы | до 150 символов; validator отклоняет длиннее |
| `title` существующей группы | не меняется; берётся из БД |
| Таймаут LLM для группировки | 60 секунд |
| Формат ответа | JSON object, без markdown |

Если новых новостей больше 60, остальные остаются `status='new'` и попадут
в следующий цикл. Если существующих групп больше 20, в LLM уходят только
20 самых свежих.

## 12. Как проверить ответ без БД

В репозитории есть готовый пример:

```powershell
python docs/examples/grouping/validate_response.py
```

Скрипт:

- читает `request.json` и `response.json`;
- вызывает настоящий `validate_group_response()`;
- печатает нормализованный результат.

Файл: [`docs/examples/grouping/validate_response.py`](examples/grouping/validate_response.py)

Это удобный способ проверять новые варианты ответа и промпта без запуска
воркера.

## 13. Совместимость и будущие изменения

Следующий трек — конструкторы промптов для **генерации** постов
(`/style`, `/persona`, `/emotions`). Он не должен менять контракт
группировщика.

### Что можно менять без breaking changes

- текст system-промпта;
- формулировки правил;
- порядок групп в ответе;
- добавлять в запрос новые поля (`schema_version`, `topic_name`,
  `language`, `source_count`, `prompt_version`);
- добавлять в ответ необязательные поля (`confidence`, `reason`);
- увеличивать/уменьшать лимиты 60/20, если JSON-схема не меняется;
- менять `system`/`user` в `prompts/grouping_v1.yaml`, если JSON-схема
  ответа не меняется.

Потребитель ответа отклоняет запрещённые поля и пишет warning о прочих
неизвестных полях. LLM должна игнорировать неизвестные поля запроса, если они
появятся.

### Что считается breaking change

- переименование `groups`, `news_item_ids`, `existing_grouped_news_id`;
- замена DB ID на `external_id` или индексы;
- требование возвращать `body`/`url` в группе;
- изменение смысла `existing_grouped_news_id`;
- отказ от правила «каждая новость ровно в одной группе»;
- переход на `item_indexes`/`clusters` из legacy-контракта.

Breaking change оформляется как версия 2 контракта и согласуется отдельно.
Старая версия должна продолжать работать на время миграции.

### Legacy

`contracts/clusters.py` (`Cluster`, `ClusterBatchResponse`, `item_indexes`)
остаётся legacy-контрактом. Текущий `GroupingSplitter` его не использует.
Не ориентируйся на него при написании промпта.

## 14. Чек-лист для Александра

- [ ] Ответ — один JSON-объект `{"groups": [...]}`.
- [ ] `groups` непустой.
- [ ] Каждая новость из `items` встречается ровно один раз.
- [ ] Нет пустых групп.
- [ ] Нет ID, которых не было в запросе.
- [ ] `existing_grouped_news_id` — только из `existing_groups` или `null`.
- [ ] Один `existing_grouped_news_id` не повторяется в разных группах.
- [ ] Новая группа имеет `existing_grouped_news_id: null`.
- [ ] `title` новой группы — короткий, по-русски, без фактов и оценок, до 150 символов.
- [ ] Нет markdown, комментариев и текста вокруг JSON.
- [ ] Нет `item_indexes`, `clusters`, `facts`, `opinions`, `summary`, `url`, `source_name`, `body`.
- [ ] Ответ проверен через `validate_response.py`.
- [ ] При изменении промпта проверены и валидные, и ошибочные примеры.

## 15. Change log

| Версия | Дата | Изменение |
|---|---|---|
| 1.0 | 2026-11-30 | Первый контракт: `groups`/`news_item_ids`, инкрементальная группировка, лимиты 60/20 |
| 1.1 | 2026-11-30 | Лимит title 150 для новых групп, запрет дублей `existing_grouped_news_id`, warning на лишние поля, кандидат промпта с уточнениями |
| 1.2 | 2026-12-01 | Финальный промпт Александра подключён из `prompts/grouping_v1.yaml`; system и user-шаблон загружаются из YAML; запрещённые поля группы отклоняются |
