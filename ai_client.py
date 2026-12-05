from dataclasses import dataclass
import os
import re
import time
from typing import Any, Mapping
from urllib.parse import urlparse

import requests

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_ENDPOINT = "/chat/completions"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TIMEOUT = 300.0
DEFAULT_CONNECT_TIMEOUT = 15.0
DEFAULT_RETRIES = 2

_TRANSIENT_HTTP_CODES = {502, 503, 504}
_DIRECT_PROXY_TOKENS = {"direct", "none", "off", "false"}

_MODEL_KEY_RE = re.compile(r"^AI_MODEL_([A-Za-z0-9]+)$")


@dataclass(frozen=True)
class ModelConfig:
    """Configuration for a selectable AI model and its API endpoint."""

    key: str
    model: str
    description: str = ""
    provider: str | None = None
    base_url: str = DEFAULT_BASE_URL
    endpoint: str = DEFAULT_ENDPOINT
    api_key: str | None = None
    username: str | None = None
    password: str | None = None
    proxy: str | None = None
    timeout: float = DEFAULT_TIMEOUT
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    retries: int = DEFAULT_RETRIES

    @property
    def label(self) -> str:
        if self.description:
            return f"{self.model} ({self.description})"
        return self.model


def _clean_env(env: Mapping[str, str], name: str) -> str | None:
    val = env.get(name)
    if val is None:
        return None
    stripped = val.strip()
    return stripped or None


def _resolve_field(
    env: Mapping[str, str],
    model_key: str,
    provider: str | None,
    field: str,
    default: str | None = None,
) -> str | None:
    model_val = _clean_env(env, f"AI_MODEL_{model_key}_{field}")
    if model_val is not None:
        return model_val
    if provider:
        prov_val = _clean_env(env, f"AI_PROVIDER_{provider.upper()}_{field}")
        if prov_val is not None:
            return prov_val
    base_val = _clean_env(env, f"AI_{field}")
    if base_val is not None:
        return base_val
    return default


def _parse_int(raw: str | None, fallback: int) -> int:
    if raw is None:
        return fallback
    try:
        return max(0, int(raw))
    except ValueError:
        return fallback


def _parse_proxy_candidates(proxy: str | None) -> tuple[list[str | None], bool]:
    """Parse AI_PROXY into a list of proxy URLs (None = direct) and trust_env flag.

    Supports:
    - None / empty -> ([None], True)  (use system env proxies if any)
    - 'direct' / 'none' -> ([None], False)  (explicitly bypass system proxies)
    - 'http://host:port,direct' -> (['http://host:port', None], False)
    """
    if not proxy:
        return [None], True
    parts = [p.strip() for p in proxy.split(",") if p.strip()]
    if not parts:
        return [None], True
    candidates: list[str | None] = []
    for part in parts:
        if part.lower() in _DIRECT_PROXY_TOKENS:
            candidates.append(None)
        else:
            candidates.append(part)
    return candidates, False


def _mask_proxy(proxy: str | None) -> str:
    if not proxy:
        return "direct"
    parsed = urlparse(proxy)
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://***@{host}{port}"
    return proxy


def _parse_timeout(raw: str | None, fallback: float = DEFAULT_TIMEOUT) -> float:
    if raw is None:
        return fallback
    try:
        return float(raw)
    except ValueError:
        return fallback


def load_model_configs(env: Mapping[str, str] | None = None) -> dict[str, ModelConfig]:
    """Load model definitions (AI_MODEL_<key>*) and provider overrides from environment."""
    source = os.environ if env is None else env

    raw_keys: list[str] = []
    for var_name in source:
        match = _MODEL_KEY_RE.match(var_name)
        if match and _clean_env(source, var_name):
            raw_keys.append(match.group(1))

    # Sort numeric keys in natural integer order first, then preserve non-numeric keys.
    numeric_keys = sorted((k for k in raw_keys if k.isdigit()), key=int)
    other_keys = [k for k in raw_keys if not k.isdigit()]
    ordered_keys = numeric_keys + other_keys

    configs: dict[str, ModelConfig] = {}
    for raw_key in ordered_keys:
        model_id = _clean_env(source, f"AI_MODEL_{raw_key}")
        if not model_id:
            continue
        provider = _clean_env(source, f"AI_MODEL_{raw_key}_PROVIDER")
        desc = _clean_env(source, f"AI_MODEL_{raw_key}_DESC") or ""
        timeout_raw = _resolve_field(source, raw_key, provider, "TIMEOUT")
        connect_timeout_raw = _resolve_field(source, raw_key, provider, "CONNECT_TIMEOUT")
        retries_raw = _resolve_field(source, raw_key, provider, "RETRIES")
        norm_key = raw_key.lower()
        configs[norm_key] = ModelConfig(
            key=norm_key,
            model=model_id,
            description=desc,
            provider=provider,
            base_url=_resolve_field(source, raw_key, provider, "BASE_URL", DEFAULT_BASE_URL) or DEFAULT_BASE_URL,
            endpoint=_resolve_field(source, raw_key, provider, "ENDPOINT", DEFAULT_ENDPOINT) or DEFAULT_ENDPOINT,
            api_key=_resolve_field(source, raw_key, provider, "API_KEY"),
            username=_resolve_field(source, raw_key, provider, "USERNAME"),
            password=_resolve_field(source, raw_key, provider, "PASSWORD"),
            proxy=_resolve_field(source, raw_key, provider, "PROXY"),
            timeout=_parse_timeout(timeout_raw),
            connect_timeout=_parse_timeout(connect_timeout_raw, DEFAULT_CONNECT_TIMEOUT),
            retries=_parse_int(retries_raw, DEFAULT_RETRIES),
        )

    if not configs:
        default_model = _clean_env(source, "AI_MODEL") or DEFAULT_MODEL
        configs["1"] = build_default_model_config(default_model, source)

    return configs


def build_default_model_config(
    model: str,
    env: Mapping[str, str] | None = None,
    key: str = "1",
    description: str = "",
) -> ModelConfig:
    """Build a ModelConfig using the default AI_* environment variables."""
    source = os.environ if env is None else env
    return ModelConfig(
        key=key,
        model=model,
        description=description,
        base_url=_clean_env(source, "AI_BASE_URL") or DEFAULT_BASE_URL,
        endpoint=_clean_env(source, "AI_ENDPOINT") or DEFAULT_ENDPOINT,
        api_key=_clean_env(source, "AI_API_KEY"),
        username=_clean_env(source, "AI_USERNAME"),
        password=_clean_env(source, "AI_PASSWORD"),
        proxy=_clean_env(source, "AI_PROXY"),
        timeout=_parse_timeout(_clean_env(source, "AI_TIMEOUT")),
        connect_timeout=_parse_timeout(_clean_env(source, "AI_CONNECT_TIMEOUT"), DEFAULT_CONNECT_TIMEOUT),
        retries=_parse_int(_clean_env(source, "AI_RETRIES"), DEFAULT_RETRIES),
    )


class AIClient:
    """Client for OpenAI-compatible chat completions with optional Basic Auth or Bearer token."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        endpoint: str = DEFAULT_ENDPOINT,
        username: str | None = None,
        password: str | None = None,
        api_key: str | None = None,
        proxy: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
    ) -> None:
        self.last_usage: dict[str, int] | None = None
        self.session = requests.Session()
        self.configure(
            base_url=base_url,
            model=model,
            endpoint=endpoint,
            username=username,
            password=password,
            api_key=api_key,
            proxy=proxy,
            timeout=timeout,
            connect_timeout=connect_timeout,
            retries=retries,
        )

    def configure(
        self,
        base_url: str,
        model: str,
        endpoint: str = DEFAULT_ENDPOINT,
        username: str | None = None,
        password: str | None = None,
        api_key: str | None = None,
        proxy: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
    ) -> None:
        """Update endpoint, model, and credentials (resetting previous auth/proxy state)."""
        self.base_url = base_url.rstrip("/")
        self.endpoint = endpoint
        self.url = f"{self.base_url}/{endpoint.lstrip('/')}"
        self.model = model
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.retries = max(0, retries)
        self.proxy_candidates, self.session.trust_env = _parse_proxy_candidates(proxy)

        first_proxy = self.proxy_candidates[0]
        self.session.proxies = {"http": first_proxy, "https": first_proxy} if first_proxy else {}
        self.session.auth = (username, password) if (username and password) else None
        if api_key:
            self.session.headers["Authorization"] = f"Bearer {api_key}"
        else:
            self.session.headers.pop("Authorization", None)

    def apply_config(self, config: ModelConfig) -> None:
        """Switch the client to use the given ModelConfig."""
        self.configure(
            base_url=config.base_url,
            model=config.model,
            endpoint=config.endpoint,
            username=config.username,
            password=config.password,
            api_key=config.api_key,
            proxy=config.proxy,
            timeout=config.timeout,
            connect_timeout=config.connect_timeout,
            retries=config.retries,
        )

    def _post_with_retries(self, payload: dict[str, Any]) -> requests.Response:
        req_timeout = (min(self.connect_timeout, self.timeout), self.timeout)
        last_exc: Exception | None = None

        for proxy_candidate in self.proxy_candidates:
            self.session.proxies = (
                {"http": proxy_candidate, "https": proxy_candidate} if proxy_candidate else {}
            )
            attempts = self.retries + 1
            for attempt in range(1, attempts + 1):
                try:
                    resp = self.session.post(self.url, json=payload, timeout=req_timeout)
                    if resp.status_code in _TRANSIENT_HTTP_CODES and attempt < attempts:
                        self.session.close()
                        time.sleep(min(2.0 * attempt, 5.0))
                        continue
                    return resp
                except (
                    requests.exceptions.ProxyError,
                    requests.exceptions.ConnectTimeout,
                    requests.exceptions.ConnectionError,
                    requests.exceptions.ChunkedEncodingError,
                ) as exc:
                    last_exc = exc
                    self.session.close()
                    if attempt < attempts:
                        time.sleep(min(1.5 * attempt, 5.0))
                        continue

        proxy_desc = ", ".join(_mask_proxy(p) for p in self.proxy_candidates)
        raise RuntimeError(
            f"Ошибка соединения/прокси ({proxy_desc}) после {self.retries + 1} попыток: {last_exc}"
        ) from last_exc

    def chat(self, messages: list[dict[str, str]]) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        resp = self._post_with_retries(payload)
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status_code} ({self.url}): {resp.text[:500]}")
        data = resp.json()
        usage = data.get("usage")
        self.last_usage = usage if isinstance(usage, dict) else None

        choices = data.get("choices")
        if choices and isinstance(choices, list):
            content = choices[0].get("message", {}).get("content")
            if content is not None:
                return str(content).strip()

        if "response" in data:
            return str(data["response"]).strip()
        if "message" in data and isinstance(data["message"], dict):
            return str(data["message"].get("content", "")).strip()

        raise RuntimeError(f"Unexpected AI response format: {data}")
