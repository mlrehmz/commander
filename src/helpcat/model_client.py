"""Send constrained planning requests to the local model server."""

from http.client import HTTPConnection, HTTPException
import json


def request_plan(prompt, system, schema, port, *, cache_prompt):
    """Return an untrusted JSON plan from the loopback chat endpoint.

    Send one system message, one user message, and the supplied schema.
    Raise ValueError for a timeout, bad HTTP result, oversized reply, or
    malformed JSON. The caller must validate command choices before use.
    """
    body = json.dumps(
        {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
            "max_tokens": 384,
            "cache_prompt": cache_prompt,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "command_plan", "schema": schema},
            },
        }
    ).encode()
    connection = HTTPConnection("127.0.0.1", port, timeout=45)
    try:
        connection.request(
            "POST", "/v1/chat/completions", body, headers={"Content-Type": "application/json"}
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"local model server returned HTTP {response.status}")
            raw = response.read(65537)
    except (OSError, HTTPException) as exc:
        raise ValueError(
            "local model unavailable. Start the CPU Inference Lab server and check --port"
        ) from exc
    finally:
        connection.close()
    try:
        if len(raw) > 65536:
            raise ValueError("response too large")
        result = json.loads(raw)
        return json.loads(result["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("the local model did not return a JSON plan") from exc
