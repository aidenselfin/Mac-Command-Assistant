"""LLM 호출(OpenAI 호환 /chat/completions). Groq gpt-oss-120b → 20b → 학교 Qwen 순서로 시도한다.
키·원문은 기록하지 않는다."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

import config

GROQ_BASE = "https://api.groq.com/openai/v1"
GROQ_MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
QWEN_DEFAULT = "Qwen3.8-Flash-Next-NVFP4"


def _post(base: str, key: str, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
          timeout: float, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"model": model, "messages": messages, "tools": tools, "tool_choice": "auto",
                               "temperature": 0.1, "max_tokens": 2048}
    payload.update(extra or {})
    req = urllib.request.Request(f"{base.rstrip('/')}/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                          "User-Agent": "SymbioPersonal/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        sys.stderr.write(f"[llm] {model} HTTP {e.code}\n")  # 코드만 남긴다
        raise


def call(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> tuple[dict[str, Any], str]:
    env = config.load_llm_env()
    errors: list[str] = []
    gkey = env.get("GROQ_API_KEY", "")
    if gkey:
        for model in GROQ_MODELS:
            for attempt in (0, 1):
                try:
                    return _post(GROQ_BASE, gkey, model, messages, tools, 25.0, {"reasoning_effort": "low"}), model
                except urllib.error.HTTPError as e:
                    errors.append(f"{model}:{e.code}")
                    if e.code not in (400, 429, 500, 502, 503, 504):
                        break
                    time.sleep(1.0 if e.code == 429 else 0.2)
                except (urllib.error.URLError, TimeoutError) as e:
                    errors.append(f"{model}:{type(e).__name__}")
    qbase, qkey = env.get("SCHOOL_QWEN_BASE_URL", ""), env.get("SCHOOL_QWEN_API_KEY", "")
    if qbase and qkey:
        model = env.get("SCHOOL_QWEN_MODEL") or QWEN_DEFAULT
        try:
            return _post(qbase, qkey, model, messages, tools, 45.0,
                         {"chat_template_kwargs": {"enable_thinking": False}}), model
        except (urllib.error.URLError, TimeoutError) as e:
            errors.append(f"qwen:{type(e).__name__}")
    raise RuntimeError("AI 호출 실패: " + (", ".join(errors) or "설정된 모델이 없습니다."))
