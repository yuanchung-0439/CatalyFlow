import httpx

from catalyflow.engine.tools import CALCULATOR_TOOL, READ_URL_TOOL, calculate, read_url


def test_calculate_basic():
    assert calculate("(3+4)*2") == "14"
    assert calculate("10/4") == "2.5"
    assert calculate("-2 ** 2") == "-4"
    assert calculate("7 // 2 + 7 % 2") == "4"


def test_calculate_rejects_names():
    assert calculate("__import__('os')").startswith("無法計算")
    assert calculate("abs(-1)").startswith("無法計算")


def test_calculate_divide_by_zero():
    assert calculate("1/0") == "無法計算：除數不能是 0。"


def test_calculate_huge_power():
    assert calculate("9**999999") == "算式太長或太大，無法計算。"
    assert calculate("1+" * 150 + "1") == "算式太長或太大，無法計算。"


def test_tool_definitions_have_names_and_parameters():
    assert CALCULATOR_TOOL["function"]["name"] == "calculator"
    assert CALCULATOR_TOOL["function"]["parameters"]["required"] == ["expression"]
    assert READ_URL_TOOL["function"]["name"] == "read_url"
    assert READ_URL_TOOL["function"]["parameters"]["required"] == ["url"]


async def public(host):
    return ["93.184.216.34"]


async def test_read_url_returns_page_text():
    page = "<html><head><style>p{}</style><script>alert(1)</script></head>" \
           "<body><h1>標題</h1>\n\n<p>第一段   文字</p></body></html>"
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=page))
    async with httpx.AsyncClient(transport=transport) as client:
        text = await read_url("https://example.com/", client=client, resolve=public)
    assert "標題" in text and "第一段 文字" in text
    assert "alert" not in text and "p{}" not in text


async def test_read_url_truncates_long_pages():
    page = "<p>" + "字" * 9000 + "</p>"
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=page))
    async with httpx.AsyncClient(transport=transport) as client:
        text = await read_url("https://example.com/", client=client, resolve=public)
    assert text.endswith("…（已截短）") and len(text) == 8000 + len("…（已截短）")


async def test_read_url_reports_http_errors():
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    async with httpx.AsyncClient(transport=transport) as client:
        assert await read_url("https://example.com/", client=client, resolve=public) == (
            "讀取失敗：HTTP 503"
        )


async def test_read_url_refuses_hostname_resolving_to_loopback():
    async def loopback(host):
        return ["127.0.0.1"]

    def never(request):
        raise AssertionError("不應送出請求")

    async with httpx.AsyncClient(transport=httpx.MockTransport(never)) as client:
        text = await read_url("http://evil.example/", client=client, resolve=loopback)
    assert text == "不能讀取內部網路的位址：evil.example"


async def test_read_url_refuses_redirect_to_private_address():
    async def resolve(host):
        return ["10.0.0.5"] if host == "10.0.0.5" else ["93.184.216.34"]

    def handler(request):
        if request.url.host == "example.com":
            return httpx.Response(302, headers={"Location": "http://10.0.0.5/admin"})
        raise AssertionError("不應連到內部位址")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        text = await read_url("https://example.com/", client=client, resolve=resolve)
    assert text == "不能讀取內部網路的位址：10.0.0.5"


async def test_read_url_refuses_metadata_address():
    async with httpx.AsyncClient() as client:
        text = await read_url("http://169.254.169.254/latest/meta-data/", client=client)
    assert text == "不能讀取內部網路的位址：169.254.169.254"


async def test_read_url_rejects_non_http_scheme():
    assert await read_url("file:///etc/passwd") == "只能讀取 http 或 https 網址。"
