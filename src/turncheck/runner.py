"""Sequential contract execution and value-free result collection."""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import time
import uuid

from .scenario import ConfigError, parse_json, request_data, resolve

MISSING = object()
MAX_EVENTS = 10_000
TRANSPORT_ERRORS = {"timeout", "tls_error", "http_error", "response_too_large",
                    "response_format", "worker_error"}


class ContractError(ValueError):
    """A response violated its declared body or SSE contract."""


def get_pointer(document, pointer):
    if not pointer:
        return document
    value = document
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            if key not in value:
                return MISSING
            value = value[key]
        elif isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]{0,9}", key):
            index = int(key)
            if index >= len(value):
                return MISSING
            value = value[index]
        else:
            return MISSING
    return value


def json_equal(left, right):
    return json.dumps(left, sort_keys=True, separators=(",", ":"), allow_nan=False) == json.dumps(
        right, sort_keys=True, separators=(",", ":"), allow_nan=False)


def assertion_holds(value, op, expected=MISSING):
    if op == "absent":
        return value is MISSING
    if op == "exists":
        return value is not MISSING
    if value is MISSING:
        return False
    if op == "eq":
        return json_equal(value, expected)
    if op == "ne":
        return not json_equal(value, expected)
    if op == "length":
        return isinstance(value, (str, list, dict)) and type(expected) is int and len(value) == expected
    if op == "contains":
        if isinstance(value, list):
            return any(json_equal(item, expected) for item in value)
        if isinstance(value, (str, dict)) and isinstance(expected, str):
            return expected in value
        return False
    if op == "type":
        kinds = {str: "string", bool: "boolean", int: "integer", float: "number",
                 dict: "object", list: "array", type(None): "null"}
        return expected == kinds.get(type(value)) or (expected == "number" and type(value) is int)
    return False


def sse_events(text, terminal, terminal_data=None):
    """Parse finite SSE per field/data framing rules, not arbitrary chunks."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()  # EOF after one newline is not a blank line.
    event, data, events = "", [], []
    for line in lines:
        if not line:
            if data:
                payload = "\n".join(data)
                item = {"event": event or "message", "data": payload}
                try:
                    item["json"] = parse_json(payload)
                except (ValueError, RecursionError, OverflowError):
                    pass
                events.append(item)
                if len(events) > MAX_EVENTS:
                    raise ContractError("too_many_events")
            event, data = "", []
            continue
        if line.startswith(":"):
            continue
        name, separator, value = line.partition(":")
        if separator and value.startswith(" "):
            value = value[1:]
        if name == "event":
            event = value
        elif name == "data":
            data.append(value)
        # id/retry and unknown fields are immaterial to a finite response.
    if data:
        raise ContractError("sse_incomplete_event")
    positions = [i for i, item in enumerate(events) if item["event"] == terminal
                 and (terminal_data is None or item["data"] == terminal_data)]
    if positions != [len(events) - 1] or not events:
        raise ContractError("sse_terminal")
    return events


def response_document(result, expect):
    status = result["status"]
    raw = base64.b64decode(result["body"], validate=True)
    media = result["content_type"].split(";", 1)[0].strip().lower()
    fmt = expect["format"]
    doc = {"status": status}
    if fmt == "empty":
        if raw:
            raise ContractError("response_not_empty")
        return doc
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise ContractError("invalid_utf8") from None
    if fmt == "json":
        if media != "application/json" and not media.endswith("+json"):
            raise ContractError("response_content_type")
        try:
            doc["json"] = parse_json(text)
        except (ValueError, RecursionError, OverflowError):
            raise ContractError("invalid_json") from None
    elif fmt == "sse":
        if media != "text/event-stream":
            raise ContractError("response_content_type")
        doc["events"] = sse_events(text, expect["terminal_event"], expect.get("terminal_data"))
    else:
        if not media.startswith("text/"):
            raise ContractError("response_content_type")
        doc["text"] = text
    return doc


def exchange(data):
    """Use a disposable process so the entire call, not each socket read, is bounded."""
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "turncheck._http_worker"],
            input=json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=data["timeout"], check=False,
        )
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except OSError:
        return {"error": "worker_error"}
    try:
        result = parse_json(completed.stdout)
        if completed.returncode or not isinstance(result, dict):
            return {"error": "worker_error"}
        if "error" in result:
            return result if result["error"] in TRANSPORT_ERRORS else {"error": "worker_error"}
        if set(result) != {"status", "content_type", "body"} or type(result["status"]) is not int:
            return {"error": "worker_error"}
        return result
    except (ValueError, RecursionError, TypeError):
        return {"error": "worker_error"}


def run(spec, override=None):
    report = {"version": 1, "scenario": spec["id"], "status": "passed", "steps": []}
    variables, run_id = {}, str(uuid.uuid4())
    for index, step in enumerate(spec["steps"], 1):
        started = time.monotonic()
        entry = {"index": index, "id": step["id"], "status": "passed", "failures": []}
        failures = entry["failures"]
        try:
            result = exchange(request_data(spec, step, override, variables, run_id))
            if "error" in result:
                failures.append({"code": result["error"]})
            else:
                entry["http_status"] = result["status"]
                expect = step["expect"]
                if result["status"] != expect["status"]:
                    failures.append({"code": "status_mismatch"})
                else:
                    doc = response_document(result, expect)
                    for number, assertion in enumerate(expect.get("assertions", []), 1):
                        value = get_pointer(doc, assertion["pointer"])
                        expected = resolve(assertion["value"], variables, run_id) if "value" in assertion else MISSING
                        if not assertion_holds(value, assertion["op"], expected):
                            failures.append({"code": "assertion_failed", "assertion": number})
                    if not failures:
                        for number, (name, pointer) in enumerate(step.get("capture", {}).items(), 1):
                            value = get_pointer(doc, pointer)
                            if value is MISSING:
                                failures.append({"code": "capture_missing", "capture": number})
                            else:
                                variables[name] = value
        except ContractError as error:
            failures.append({"code": str(error)})
        except (ConfigError, KeyError, ValueError, UnicodeError, OverflowError, RecursionError, TypeError):
            # Dynamic interpolation can fail (e.g. object captured where a path
            # scalar is required). Never echo a response, request, or secret.
            failures.append({"code": "request_resolution"})
        entry["duration_ms"] = round((time.monotonic() - started) * 1000)
        if failures:
            entry["status"] = "failed"
            report["status"] = "failed"
        report["steps"].append(entry)
        if failures:
            break  # prevent dependent writes after an unexpected result
    report["remaining_steps"] = len(spec["steps"]) - len(report["steps"])
    return report
