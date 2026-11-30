# Следующие задачи

## Промпты от Александра

- [x] **Финальный промпт персоны «Жириновский»**
  - Получен, заменил `prompts/Persona/zhirinovsky_persona.txt`.
  - Выполнен seed, блок обновлён в БД.

- [x] **Промпты эмоций**
  - Получены `neutral_emotion.txt` и `no_emotion.txt`.
  - Добавлены в `prompts/Emotion/` и `PROMPT_BLOCK_DEFINITIONS`.
  - Выполнен seed, обе эмоции доступны в `/emotions`.

### Проверки

- [x] Обновлены `docs/GENERATOR_CONTRACT.md` и README.
- [x] Обновлены тесты состава системных блоков.
- [x] Прогнаны pytest и `ruff`.
- [ ] Проверить живой предпросмотр и генерацию с `USE_STUBS=0`.
