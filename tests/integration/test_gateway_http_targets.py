"""A relative API URL may itself carry an absolute callback URL."""

import asyncio

from tests.integration.standin_http import Reply, StandIn

from hermes.gateway.platforms.http_client import Web


def test_nested_url_does_not_replace_the_platform_base() -> None:
    async def read(server: StandIn) -> None:
        async with Web(server.url + "/api/") as web:
            relative = "/updates?callback=https://example.invalid/next"
            assert web.url(relative) == server.url + "/api" + relative
            assert await web.download(relative, 100) == b"one\ntwo"
            assert [line async for line in web.lines("GET", relative)] == ["one", "two"]
            assert (await web.request("GET", server.url + "/direct")).body == b"direct"

    with StandIn({"/api/updates": Reply(b"one\ntwo"), "/direct": Reply(b"direct")}) as server:
        asyncio.run(read(server))
        assert [r.path for r in server.requests] == ["/api/updates", "/api/updates", "/direct"]
        assert [r.query["callback"] for r in server.requests[:2]] == [["https://example.invalid/next"]] * 2
