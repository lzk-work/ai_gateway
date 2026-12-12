from __future__ import annotations

from typing import Any

from ai_gateway.clients.openai_chat_client import OpenAIChatClient, extract_chat_text
from ai_gateway.clients.openai_chat_client import build_responses_payload, extract_responses_text


class TuziTextGateway:
    def __init__(self, gateway_config) -> None:
        self.client = OpenAIChatClient(gateway_config)

    def call(
        self,
        *,
        prompt: str,
        model: str,
        max_tokens: int,
        temperature: float,
        image_urls: list[str] | None = None,
        image_detail: str = "auto",
        api_mode: str = "chat_completions",
        image_source_labels: list[str] | None = None,
    ) -> tuple[str, str | None, int, dict[str, Any]]:
        content: str | list[dict[str, Any]] = prompt
        if image_urls:
            content = [{"type": "text", "text": prompt}]
            for index, url in enumerate(image_urls):
                if image_source_labels:
                    content.append({"type": "text", "text": f"图片来源：{image_source_labels[index]}"})
                content.append({
                    "type": "image_url",
                    "image_url": {"url": url, "detail": image_detail},
                })
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if api_mode == "responses":
            response, latency_ms = self.client.responses_completions(build_responses_payload(payload))
            text = extract_responses_text(response)
        elif api_mode == "chat_completions":
            response, latency_ms = self.client.chat_completions(payload)
            text = extract_chat_text(response)
        else:
            raise ValueError(f"不支持的 api_mode: {api_mode}")
        if not text.strip():
            raise RuntimeError("兔子 API 返回成功但没有文本")
        return text, response.get("id"), latency_ms, response
