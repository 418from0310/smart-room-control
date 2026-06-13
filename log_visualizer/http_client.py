"""本地 Web API 请求工具（绕过系统 HTTP 代理，避免 127.0.0.1 502）。"""

from __future__ import annotations

import json
from typing import Any
from urllib.request import ProxyHandler, build_opener

# 直连 opener：不读取 http_proxy / https_proxy 环境变量
_NO_PROXY_OPENER = build_opener(ProxyHandler({}))


def fetch_api_status(base_url: str, *, timeout: float = 5) -> dict[str, Any]:
    """GET {base_url}/api/status，返回 JSON 字典。"""
    url = f"{base_url.rstrip('/')}/api/status"
    with _NO_PROXY_OPENER.open(url, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"期望 JSON 对象，实际为 {type(data).__name__}")
    return data
