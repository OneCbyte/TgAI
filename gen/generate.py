import re
from pathlib import Path

import yaml


PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

LENGTH_CAPS = {"short": 400, "medium": 800, "long": 1600}
DEFAULT_MAX_CHARS = 800
MAX_SOURCE_CHARS = 8000
MAX_TOTAL_SOURCE_CHARS = 32000
MAX_SYSTEM_CHARS = 12000


class PromptBuildError(ValueError):
    pass

STYLE_INSTRUCTIONS = {
    "news": "Пиши строго новостным стилем: только факты, без оценок и эмоций.",
    "digest": (
        "Сначала название темы, затем объясни простыми словами, как другу, "
        "что произошло."
    ),
    "mixed": (
        "Напиши новость, а в конце добавь короткий эмоциональный комментарий."
    ),
}
EMOTION_INSTRUCTIONS = {
    "neutral": "",
    "aggressive": "Тон резкий, агрессивный.",
    "melancholic": "Тон меланхоличный, грустный.",
    "cheerful": "Тон весёлый, оптимистичный.",
}


def load_base_prompt() -> str:
    prompt_path = PROMPTS_DIR / "base_prompt.txt"
    return prompt_path.read_text(encoding="utf-8").strip()


def load_prompt(prompt_id: str) -> dict:
    prompt_path = PROMPTS_DIR / f"{prompt_id}.yaml"
    with prompt_path.open(encoding="utf-8") as prompt_file:
        prompt = yaml.safe_load(prompt_file)

    system_file = prompt.get("system_file")
    if system_file:
        system_path = PROMPTS_DIR / system_file
        prompt["system"] = system_path.read_text(encoding="utf-8").strip()
    return prompt


def to_plain_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"(?m)^[ \t]*#+[ \t]*", "", text)
    text = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text)
    return text


def utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def trim_utf16(text: str, limit: int = 4096) -> str:
    if utf16_len(text) <= limit:
        return text
    if limit <= 0:
        return ""

    ellipsis = "…"
    content_limit = limit - utf16_len(ellipsis)
    result = []
    result_length = 0

    for part in re.findall(r"\S+|\s+", text):
        part_length = utf16_len(part)
        if result_length + part_length > content_limit:
            break
        result.append(part)
        result_length += part_length

    return "".join(result).rstrip() + ellipsis


def resolve_max_chars(
    post_length: str | None,
    post_length_custom: int | None,
) -> int:
    if post_length == "custom" and post_length_custom:
        return int(post_length_custom)
    return LENGTH_CAPS.get(post_length or "medium", DEFAULT_MAX_CHARS)


def build_system_prompt(
    base: str,
    *,
    post_style: str,
    post_style_prompt: str | None,
    post_persona_prompt: str | None = None,
    post_emotion: str,
    post_emotion_prompt: str | None,
    max_chars: int,
) -> str:
    parts = [base.strip()]
    if post_style == "custom" and post_style_prompt:
        parts.append(post_style_prompt.strip())
    else:
        parts.append(STYLE_INSTRUCTIONS.get(post_style, STYLE_INSTRUCTIONS["news"]))

    if post_persona_prompt:
        parts.append(post_persona_prompt.strip())

    if post_emotion == "custom" and post_emotion_prompt:
        parts.append(post_emotion_prompt.strip())
    else:
        emotion = EMOTION_INSTRUCTIONS.get(post_emotion, "")
        if emotion:
            parts.append(emotion)

    parts.append(f"Уложись в {max_chars} символов.")
    prompt = "\n".join(part for part in parts if part)
    if utf16_len(prompt) > MAX_SYSTEM_CHARS:
        raise PromptBuildError(
            f"System prompt is too long: {utf16_len(prompt)} > "
            f"{MAX_SYSTEM_CHARS}"
        )
    return prompt


async def generate_post_from_group(
    group,
    sources: list,
    topic_name: str,
    llm_client,
    prompt_id: str = "generate_post_v1",
    *,
    post_length: str = "medium",
    post_length_custom: int | None = None,
    post_style: str = "news",
    post_style_prompt: str | None = None,
    post_persona_prompt: str | None = None,
    post_emotion: str = "neutral",
    post_emotion_prompt: str | None = None,
) -> str:
    prompt = load_prompt(prompt_id)
    source_blocks: list[str] = []
    for source in sources:
        body = source.body or source.title or ""
        body = trim_utf16(body, MAX_SOURCE_CHARS)
        source_blocks.append(
            "Источник: "
            f"{source.source_name}\n"
            f"Заголовок источника: {source.title}\n"
            f"Текст:\n{body or '[текст отсутствует]'}"
        )
    sources_text = trim_utf16(
        "\n\n".join(source_blocks),
        MAX_TOTAL_SOURCE_CHARS,
    )
    user_content = prompt["user"].format(
        topic=topic_name,
        title=group.title,
        sources=sources_text,
    )
    max_chars = resolve_max_chars(post_length, post_length_custom)
    system_content = build_system_prompt(
        prompt.get("system", ""),
        post_style=post_style,
        post_style_prompt=post_style_prompt,
        post_persona_prompt=post_persona_prompt,
        post_emotion=post_emotion,
        post_emotion_prompt=post_emotion_prompt,
        max_chars=max_chars,
    )
    messages = [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]
    raw = await llm_client.chat(messages)
    text = to_plain_text(raw).strip()
    return trim_utf16(text, max_chars)


async def generate_post(
    cluster,
    llm_client,
    prompt_id: str = "generate_post_v0",
    *,
    post_length: str = "medium",
    post_length_custom: int | None = None,
    post_style: str = "news",
    post_style_prompt: str | None = None,
    post_emotion: str = "neutral",
    post_emotion_prompt: str | None = None,
) -> str:
    prompt = load_prompt(prompt_id)
    summary = getattr(cluster, "title", None) or getattr(cluster, "summary", "") or ""
    facts = getattr(cluster, "facts", None) or []
    facts_str = "\n".join(f"- {fact}" for fact in facts) if facts else ""
    user_content = prompt["user"].format(summary=summary, facts=facts_str)
    max_chars = resolve_max_chars(post_length, post_length_custom)
    system_content = build_system_prompt(
        prompt.get("system", ""),
        post_style=post_style,
        post_style_prompt=post_style_prompt,
        post_emotion=post_emotion,
        post_emotion_prompt=post_emotion_prompt,
        max_chars=max_chars,
    )
    messages = [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]

    raw = await llm_client.chat(messages)
    text = to_plain_text(raw).strip()
    return trim_utf16(text, max_chars)
