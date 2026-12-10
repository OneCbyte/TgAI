import json

import pytest

from bot.topic_keywords import (
    TopicKeywordError,
    generate_topic_keywords,
    keyword_messages,
    parse_manual_keywords,
    parse_topic_keywords_response,
)


class FakeKeywordLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.messages = []
        self.kwargs = {}

    async def chat(self, messages, **kwargs):
        self.messages = messages
        self.kwargs = kwargs
        return self.reply


def test_parse_topic_keywords_response_accepts_fenced_json():
    raw = """```json
    {"include_keywords":["ставка","ЦБ","ставка"],
     "synonyms":["регулятор"],
     "exclude_keywords":["спорт"]}
    ```"""

    profile = parse_topic_keywords_response(raw)

    assert profile.include_keywords == ["ставка", "ЦБ"]
    assert profile.synonyms == ["регулятор"]
    assert profile.exclude_keywords == ["спорт"]


def test_parse_topic_keywords_response_rejects_invalid_json_and_fields():
    with pytest.raises(TopicKeywordError):
        parse_topic_keywords_response("not json")
    with pytest.raises(TopicKeywordError):
        parse_topic_keywords_response(
            json.dumps({"include_keywords": ["x"]})
        )
    with pytest.raises(TopicKeywordError):
        parse_topic_keywords_response(
            json.dumps(
                {
                    "include_keywords": "x",
                    "synonyms": [],
                    "exclude_keywords": [],
                }
            )
        )


@pytest.mark.asyncio
async def test_generate_topic_keywords_uses_json_mode_and_prompt():
    reply = json.dumps(
        {
            "include_keywords": ["ключевая ставка"],
            "synonyms": ["ЦБ"],
            "exclude_keywords": ["спорт"],
        },
        ensure_ascii=False,
    )
    llm = FakeKeywordLLM(reply)

    profile = await generate_topic_keywords(
        llm,
        "Экономика",
        "Новости о ключевой ставке и решениях ЦБ",
        channel_id=42,
    )

    assert profile.include_keywords == ["ключевая ставка"]
    assert llm.kwargs["json_mode"] is True
    assert "Экономика" in llm.messages[-1]["content"]
    assert "ключевой ставке" in llm.messages[-1]["content"]


def test_manual_keywords_are_parsed_by_sections():
    profile = parse_manual_keywords(
        "включить: ключевая ставка, ЦБ\n"
        "синонимы: регулятор, Банк России\n"
        "исключить: спорт, погода"
    )
    assert profile.include_keywords == ["ключевая ставка", "ЦБ"]
    assert profile.synonyms == ["регулятор", "Банк России"]
    assert profile.exclude_keywords == ["спорт", "погода"]

    freeform = parse_manual_keywords("ставка, инфляция")
    assert freeform.include_keywords == ["ставка", "инфляция"]


def test_keyword_messages_load_functional_prompt():
    messages = keyword_messages("Тема", "Описание")
    assert "верификатор" not in messages[0]["content"].lower()
    assert "JSON" in messages[0]["content"]
    assert "Тема" in messages[-1]["content"]
