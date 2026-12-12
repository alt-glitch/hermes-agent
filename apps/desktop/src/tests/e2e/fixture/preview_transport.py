"""Loaded only from a private test home's PYTHONPATH. Offline provider bytes."""

import json
import os
from pathlib import Path

import httpx

directory = Path(__file__).parent
original = httpx.HTTPTransport.handle_request


def handle_request(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
    if request.url.host in {"localhost", "127.0.0.1", "::1"}:
        return original(self, request)
    with (directory / "lookups.log").open("a") as log:
        print(request.url, file=log)
    if str(request.url) == "https://api.github.com/repos/story/demo/pulls/91":
        assert request.headers["authorization"] == "Bearer story-token"
        return httpx.Response(200, json={
            "title": "Fix reservation calendar", "body": "Allows **Friday** bookings", "merged": True,
            "base": {"ref": "main", "repo": {"private": True}}, "head": {"ref": "calendar"},
            "user": {"login": "ada"}, "additions": 30, "deletions": 2,
        })
    if str(request.url) == "https://api.linear.app/graphql":
        assert request.headers["authorization"] == "story-linear"
        assert json.loads(request.content)["variables"]["id"] == "CAL-17"
        return httpx.Response(200, json={"data": {
            "organization": {"urlKey": "story"},
            "issue": {"identifier": "CAL-17", "title": "Extend opening hours",
                      "state": {"name": "Testing", "type": "started"},
                      "assignee": {"displayName": "Omar"}, "labels": {"nodes": [{"name": "hours"}]}},
        }})
    return httpx.Response(404)


httpx.HTTPTransport.handle_request = handle_request
(directory / f"mock-{os.getpid()}").touch()
