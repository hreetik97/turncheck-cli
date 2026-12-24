"""Private bounded HTTP worker. Requests, including secrets, arrive via stdin.

The parent owns a total wall-clock deadline; terminating this process also
ends slow DNS resolution, headers, or a streaming response that never finishes.
"""

from __future__ import annotations

import base64
import http.client
import json
import socket
import ssl
import sys


def exchange(spec):
    connection = None
    try:
        cls = http.client.HTTPSConnection if spec["scheme"] == "https" else http.client.HTTPConnection
        connection = cls(spec["host"], spec["port"], timeout=spec["timeout"])
        body = spec["body"].encode("utf-8") if spec["body"] is not None else None
        connection.request(spec["method"], spec["path"], body=body, headers=spec["headers"])
        response = connection.getresponse()
        # http.client does not follow redirects or use environment HTTP proxies.
        content_type = response.getheader("Content-Type", "")
        if len(content_type) > 256:
            return {"error": "response_format"}
        length = response.getheader("Content-Length")
        no_body = spec["method"] == "HEAD" or response.status in {204, 304}
        if not no_body and length is not None and length.isdecimal() and int(length) > spec["limit"]:
            return {"error": "response_too_large"}
        data = response.read(spec["limit"] + 1)
        if len(data) > spec["limit"]:
            return {"error": "response_too_large"}
        return {
            "status": response.status,
            "content_type": content_type,
            "body": base64.b64encode(data).decode("ascii"),
        }
    except (TimeoutError, socket.timeout):
        return {"error": "timeout"}
    except ssl.SSLError:
        return {"error": "tls_error"}
    except (OSError, http.client.HTTPException, ValueError, UnicodeError):
        return {"error": "http_error"}
    finally:
        if connection is not None:
            connection.close()


def main():
    # Never print exception messages, URLs, headers or bodies to process stderr.
    try:
        spec = json.load(sys.stdin)
        result = exchange(spec)
        print(json.dumps(result, separators=(",", ":")))
    except Exception:
        print('{"error":"worker_error"}')
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
