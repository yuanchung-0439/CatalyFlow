"""Agent 可以使用的內建工具：計算機與讀取網頁。"""

import ast
import asyncio
import ipaddress
import operator
import socket
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

MAX_EXPRESSION_CHARS = 200
MAX_EXPONENT = 100
MAX_PAGE_CHARS = 8000
MAX_REDIRECTS = 5
TRUNCATED = "…（已截短）"
TOO_BIG = "算式太長或太大，無法計算。"
NOT_SUPPORTED = "無法計算：只支援數字與 + - * / ( ) 等運算。"

CALCULATOR_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "calculator",
        "description": "計算數學算式，例如 (3+4)*2。",
        "parameters": {
            "type": "object",
            "properties": {"expression": {"type": "string", "description": "要計算的算式"}},
            "required": ["expression"],
        },
    },
}
READ_URL_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "read_url",
        "description": "讀取公開網頁的文字內容。",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "要讀取的網址"}},
            "required": ["url"],
        },
    },
}

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = (ast.UAdd, ast.USub)


class _Unsupported(Exception):
    pass


class _TooBig(Exception):
    pass


def _evaluate(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        constant: float | int = node.value  # type: ignore[assignment]
        return constant
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        value = _evaluate(node.operand)
        return -value if isinstance(node.op, ast.USub) else +value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise _TooBig
        result: float | int = _BINARY[type(node.op)](left, right)
        return result
    raise _Unsupported


def calculate(expression: str) -> str:
    """安全地計算算式；不使用 eval，只接受數字與四則運算。"""
    if len(expression) > MAX_EXPRESSION_CHARS:
        return TOO_BIG
    try:
        value = _evaluate(ast.parse(expression.strip(), mode="eval"))
    except ZeroDivisionError:
        return "無法計算：除數不能是 0。"
    except (_TooBig, OverflowError):
        return TOO_BIG
    except (_Unsupported, SyntaxError, TypeError, ValueError):
        return NOT_SUPPORTED
    if isinstance(value, complex):
        return NOT_SUPPORTED
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return f"{value:.10g}"
    return str(value)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _page_text(response: httpx.Response) -> str:
    body = response.text
    if "html" in response.headers.get("content-type", "html") or body.lstrip().startswith("<"):
        parser = _TextExtractor()
        parser.feed(body)
        body = " ".join(parser.parts)
    text = " ".join(body.split())
    return text if len(text) <= MAX_PAGE_CHARS else text[:MAX_PAGE_CHARS] + TRUNCATED


def _is_internal(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return (
        ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified
    )


async def _system_resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def read_url(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    resolve: Callable[[str], Awaitable[list[str]]] | None = None,
) -> str:
    """讀取公開網頁的文字。每次請求（含重新導向）前都檢查主機不是內部位址。"""
    lookup = resolve or _system_resolve
    context = nullcontext(client) if client is not None else httpx.AsyncClient(timeout=20)
    async with context as active:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(current)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                return "只能讀取 http 或 https 網址。"
            host = parts.hostname
            try:
                addresses = [host] if _is_ip(host) else await lookup(host)
            except OSError:
                return f"讀取失敗：找不到網站 {host}。"
            if not addresses or any(_is_internal(a) for a in addresses):
                return f"不能讀取內部網路的位址：{host}"
            try:
                response = await active.get(current, follow_redirects=False)
            except httpx.HTTPError:
                return f"讀取失敗：無法連線到 {host}。"
            if response.is_redirect and "location" in response.headers:
                current = urljoin(current, response.headers["location"])
                continue
            if response.status_code >= 400:
                return f"讀取失敗：HTTP {response.status_code}"
            return _page_text(response)
    return "讀取失敗：重新導向太多次。"


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True
