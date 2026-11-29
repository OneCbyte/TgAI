import re
from pathlib import Path

import yaml


PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def load_prompt(prompt_id: str) -> dict:
    prompt_path = PROMPTS_DIR / f"{prompt_id}.yaml"
    with prompt_path.open(encoding="utf-8") as prompt_file:
        return yaml.safe_load(prompt_file)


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


async def generate_post(
    cluster,
    llm_client,
    prompt_id: str = "generate_post_v0",
) -> str:
    prompt = load_prompt(prompt_id)
    summary = cluster.summary or ""
    facts = cluster.facts or []
    facts_str = "\n".join(f"- {fact}" for fact in facts) if facts else ""
    user_content = prompt["user"].format(summary=summary, facts=facts_str)
    messages = [
        {"role": "system", "content": prompt.get("system", "")},
        {"role": "user", "content": user_content},
    ]

    raw = await llm_client.chat(messages)
    text = to_plain_text(raw).strip()
    return trim_utf16(text, 4096)
