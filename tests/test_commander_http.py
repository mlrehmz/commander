import json

import pytest

from helpcat.model_client import request_plan


def test_request_plan_sends_openai_compatible_json_schema_request(monkeypatch):
    plan = {"steps": [{"path": "ls", "options": {}, "args": ["."]}], "question": ""}
    response_body = json.dumps({"choices": [{"message": {"content": json.dumps(plan)}}]}).encode()
    calls = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            calls["response_limit"] = size
            return response_body

    class Connection:
        def __init__(self, host, port, *, timeout):
            calls["connection"] = (host, port, timeout)

        def request(self, method, path, body, *, headers):
            calls["request"] = (method, path, json.loads(body), headers)

        def getresponse(self):
            return Response()

        def close(self):
            calls["closed"] = True

    monkeypatch.setattr("helpcat.model_client.HTTPConnection", Connection)
    schema = {"type": "object", "properties": {"steps": {"type": "array"}}}
    result = request_plan(
        "List current files", "Choose from catalog", schema, 8123, cache_prompt=True
    )

    assert result == plan
    assert calls["connection"] == ("127.0.0.1", 8123, 45)
    method, path, body, headers = calls["request"]
    assert (method, path) == ("POST", "/v1/chat/completions")
    assert body["messages"] == [
        {"role": "system", "content": "Choose from catalog"},
        {"role": "user", "content": "List current files"},
    ]
    assert body["temperature"] == 0
    assert body["max_tokens"] == 384
    assert body["cache_prompt"] is True
    assert body["response_format"]["json_schema"]["schema"] == schema
    assert headers == {"Content-Type": "application/json"}
    assert calls["response_limit"] == 65537
    assert calls["closed"]


def test_request_plan_reports_local_model_connection_failure(monkeypatch):
    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            raise OSError("connection refused")

        def close(self):
            pass

    monkeypatch.setattr("helpcat.model_client.HTTPConnection", Connection)
    with pytest.raises(ValueError, match="Start the CPU Inference Lab server"):
        request_plan("request", "system", {}, 8080, cache_prompt=False)
