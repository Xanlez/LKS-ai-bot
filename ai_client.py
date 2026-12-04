from typing import Any

import requests


class AIClient:
    """Client for OpenAI-compatible chat completions with optional Basic Auth or Bearer token."""

    def __init__(
        self,
        base_url: str,
        model: str = "5.1.0",
        endpoint: str = "/v1/chat/completions",
        username: str | None = None,
        password: str | None = None,
        api_key: str | None = None,
        proxy: str | None = None,
        timeout: float = 300.0,
    ) -> None:
        self.url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        self.model = model
        self.timeout = timeout
        self.last_usage: dict[str, int] | None = None
        self.session = requests.Session()
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}
        if username and password:
            self.session.auth = (username, password)
        if api_key:
            self.session.headers["Authorization"] = f"Bearer {api_key}"

    def chat(self, messages: list[dict[str, str]]) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        resp = self.session.post(self.url, json=payload, timeout=self.timeout)
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status_code} ({self.url}): {resp.text[:500]}")
        data = resp.json()
        usage = data.get("usage")
        self.last_usage = usage if isinstance(usage, dict) else None

        choices = data.get("choices")
        if choices and isinstance(choices, list):
            return choices[0]["message"]["content"].strip()

        if "response" in data:
            return str(data["response"]).strip()
        if "message" in data and isinstance(data["message"], dict):
            return str(data["message"].get("content", "")).strip()

        raise RuntimeError(f"Unexpected AI response format: {data}")
