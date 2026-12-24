"""Strict v1 scenario validation and safe, one-pass interpolation."""

from __future__ import annotations

import ipaddress
import json
import math
import os
import re
from pathlib import Path
from urllib.parse import quote, urlsplit

MAX_SCENARIO = 1_048_576
MAX_RESPONSE = 5_242_880
MAX_REQUEST = 262_144
MAX_STEPS = 100
ID = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
TOKEN = re.compile(r"\{\{(env|var|run)\.([A-Za-z_][A-Za-z0-9_]{0,127})\}\}")
HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
FORMATS = {"json", "sse", "text", "empty"}
OPS = {"eq", "ne", "exists", "absent", "length", "contains", "type"}
FORBIDDEN_HEADERS = {
    "host", "content-length", "transfer-encoding", "connection", "expect",
    "te", "trailer", "upgrade", "proxy-authorization", "proxy-connection",
}


class ConfigError(ValueError):
    """Safe, value-free configuration error."""


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def reject_constant(_):
    raise ValueError("non-finite number")


def finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def bounded_int(text):
    if len(text.lstrip("-")) > 1024:
        raise ValueError("integer exceeds bounds")
    return int(text)


def parse_json(data):
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=reject_constant,
                      parse_float=finite_float, parse_int=bounded_int)


def object_fields(value, required, optional, where):
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: expected object")
    if not required <= value.keys() or value.keys() - required - optional:
        raise ConfigError(f"{where}: missing or unexpected fields")


def bounded_number(value, low, high, where, *, integer=False):
    typ = type(value)
    if typ not in ({int} if integer else {int, float}) or not low <= value <= high:
        raise ConfigError(f"{where}: value outside allowed range")
    return value


def checked_id(value, where):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ConfigError(f"{where}: use a lowercase public identifier")


def checked_pointer(value, where):
    if not isinstance(value, str) or (value and not value.startswith("/")):
        raise ConfigError(f"{where}: invalid JSON pointer")
    if re.search(r"~(?:[^01]|$)", value):
        raise ConfigError(f"{where}: invalid JSON pointer escape")


def base_url(value):
    if not isinstance(value, str) or not value or any(c.isspace() or ord(c) < 32 for c in value):
        raise ConfigError("base_url: expected an HTTP(S) origin")
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ConfigError("base_url: invalid origin") from None
    if (parsed.scheme not in {"http", "https"} or not host or
            parsed.username is not None or parsed.password is not None or
            parsed.path not in {"", "/"} or "?" in value or "#" in value or
            "%" in parsed.netloc or "\\" in parsed.netloc or
            port == 0):
        raise ConfigError("base_url: expected an HTTP(S) origin without credentials, path, query or fragment")
    try:
        host.encode("ascii")
        address = ipaddress.ip_address(host)
    except UnicodeEncodeError:
        raise ConfigError("base_url: use ASCII/Punycode hostname") from None
    except ValueError:
        address = None
        if not re.fullmatch(r"[A-Za-z0-9.-]+", host) or host.startswith(".") or ".." in host:
            raise ConfigError("base_url: invalid hostname")
    if parsed.scheme == "http" and host != "localhost" and not (address and address.is_loopback):
        raise ConfigError("base_url: plain HTTP is allowed only on loopback")
    return parsed


def checked_path(value):
    if (not isinstance(value, str) or not value.startswith("/") or value.startswith("//")
            or "\\" in value or "#" in value or any(ord(c) <= 32 or ord(c) == 127 for c in value)
            or len(value) > 8192):
        raise ConfigError("request.path: expected a relative path beginning with one slash")


def _references(text, available, where, *, path=False, check_env=True):
    for match in TOKEN.finditer(text):
        kind, name = match.groups()
        if kind == "var" and name not in available:
            raise ConfigError(f"{where}: unresolved capture reference")
        if kind == "run" and name != "id":
            raise ConfigError(f"{where}: unknown run reference")
        if kind == "env":
            if path:
                raise ConfigError(f"{where}: environment values cannot be used in request paths")
            if check_env and (name not in os.environ or not os.environ[name]):
                raise ConfigError(f"{where}: a required environment value is missing")
    rest = TOKEN.sub("", text)
    if "{{" in rest or "}}" in rest:
        raise ConfigError(f"{where}: malformed placeholder")


def check_template(value, available, where, *, path=False, check_env=True):
    if isinstance(value, str):
        _references(value, available, where, path=path, check_env=check_env)
    elif isinstance(value, list):
        for child in value:
            check_template(child, available, where, check_env=check_env)
    elif isinstance(value, dict):
        for key, child in value.items():
            if "{{" in key or "}}" in key:
                raise ConfigError(f"{where}: placeholders are not allowed in object keys")
            check_template(child, available, where, check_env=check_env)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ConfigError(f"{where}: non-finite number")


def checked_headers(value, available, where, *, check_env=True):
    if not isinstance(value, dict) or len(value) > 50:
        raise ConfigError(f"{where}: expected at most 50 headers")
    seen = set()
    for name, template in value.items():
        lower = name.lower()
        if (not HEADER.fullmatch(name) or lower in FORBIDDEN_HEADERS or lower in seen
                or lower.startswith("proxy-") or not isinstance(template, str)):
            raise ConfigError(f"{where}: invalid or forbidden header")
        seen.add(lower)
        if "\r" in template or "\n" in template:
            raise ConfigError(f"{where}: invalid header value")
        check_template(template, available, where, check_env=check_env)


def load_scenario(path, override=None, *, check_env=True):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_SCENARIO + 1)
    except OSError:
        raise ConfigError("scenario: unable to read file") from None
    if len(raw) > MAX_SCENARIO:
        raise ConfigError("scenario: exceeds 1 MiB")
    try:
        spec = parse_json(raw)
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ConfigError("scenario: invalid JSON (duplicate keys and non-finite numbers are rejected)") from None
    validate(spec, override, check_env=check_env)
    return spec


def validate(spec, override=None, *, check_env=True):
    object_fields(spec, {"version", "id", "steps"},
                  {"base_url", "timeout_seconds", "max_response_bytes", "headers"}, "scenario")
    if type(spec["version"]) is not int or spec["version"] != 1:
        raise ConfigError("scenario: version must be 1")
    checked_id(spec["id"], "scenario.id")
    base_url(override if override is not None else spec.get("base_url"))
    bounded_number(spec.get("timeout_seconds", 10), 0.1, 120, "scenario.timeout_seconds")
    bounded_number(spec.get("max_response_bytes", 262_144), 1, MAX_RESPONSE,
                   "scenario.max_response_bytes", integer=True)
    checked_headers(spec.get("headers", {}), set(), "scenario.headers", check_env=check_env)
    steps = spec["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise ConfigError("scenario.steps: expected 1–100 ordered steps")
    step_ids, available = set(), set()
    for index, step in enumerate(steps, 1):
        where = f"step {index}"
        object_fields(step, {"id", "request", "expect"}, {"capture", "timeout_seconds", "max_response_bytes"}, where)
        checked_id(step["id"], where)
        if step["id"] in step_ids:
            raise ConfigError(f"{where}: duplicate step id")
        step_ids.add(step["id"])
        if "timeout_seconds" in step:
            bounded_number(step["timeout_seconds"], 0.1, 120, where + ".timeout_seconds")
        if "max_response_bytes" in step:
            bounded_number(step["max_response_bytes"], 1, MAX_RESPONSE, where + ".max_response_bytes", integer=True)
        req = step["request"]
        object_fields(req, {"method", "path"}, {"headers", "body"}, where + ".request")
        if not isinstance(req["method"], str) or req["method"] not in METHODS:
            raise ConfigError(f"{where}: invalid HTTP method")
        checked_path(req["path"])
        check_template(req["path"], available, where + ".request.path", path=True, check_env=check_env)
        checked_headers(req.get("headers", {}), available, where + ".headers", check_env=check_env)
        if "body" in req:
            check_template(req["body"], available, where + ".request.body", check_env=check_env)
        exp = step["expect"]
        object_fields(exp, {"status", "format"}, {"terminal_event", "terminal_data", "assertions"}, where + ".expect")
        bounded_number(exp["status"], 100, 599, where + ".expect.status", integer=True)
        if not isinstance(exp["format"], str) or exp["format"] not in FORMATS:
            raise ConfigError(f"{where}: invalid response format")
        if exp["format"] == "sse":
            event = exp.get("terminal_event")
            if (not isinstance(event, str) or not 1 <= len(event) <= 128
                    or any(ord(c) < 32 or ord(c) == 127 for c in event)):
                raise ConfigError(f"{where}: invalid terminal event name")
            if "terminal_data" in exp and (not isinstance(exp["terminal_data"], str)
                                           or len(exp["terminal_data"]) > 4096):
                raise ConfigError(f"{where}: terminal_data must be an exact string of at most 4096 characters")
        elif "terminal_event" in exp or "terminal_data" in exp:
            raise ConfigError(f"{where}: terminal settings are specific to SSE")
        assertions = exp.get("assertions", [])
        if not isinstance(assertions, list) or len(assertions) > 100:
            raise ConfigError(f"{where}: expected at most 100 assertions")
        for assertion in assertions:
            object_fields(assertion, {"pointer", "op"}, {"value"}, where + ".assertion")
            checked_pointer(assertion["pointer"], where + ".assertion.pointer")
            op = assertion["op"]
            if not isinstance(op, str) or op not in OPS:
                raise ConfigError(f"{where}: unknown assertion operator")
            if ("value" in assertion) == (op in {"exists", "absent"}):
                raise ConfigError(f"{where}: invalid assertion value")
            if "value" in assertion:
                check_template(assertion["value"], available, where + ".assertion.value", check_env=check_env)
        captures = step.get("capture", {})
        if not isinstance(captures, dict) or len(captures) > 50:
            raise ConfigError(f"{where}: expected at most 50 captures")
        for name, pointer in captures.items():
            if not NAME.fullmatch(name) or name in available:
                raise ConfigError(f"{where}: invalid or duplicate capture name")
            checked_pointer(pointer, where + ".capture")
            available.add(name)


def _resolve_ref(kind, name, variables, run_id):
    if kind == "var":
        return variables[name]
    if kind == "env":
        return os.environ[name]
    return run_id


def scalar_text(value):
    if isinstance(value, str):
        return value
    if value is None or type(value) in {int, float, bool}:
        return json.dumps(value, allow_nan=False)
    raise ConfigError("interpolation: scalar required")


def resolve(value, variables, run_id, *, path=False, limit=MAX_RESPONSE):
    """Bound expansion before joining repeated captured values or serializing."""
    remaining = limit

    def charge(size):
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise ConfigError("interpolation: expanded value exceeds bounds")

    def render(item):
        if isinstance(item, list):
            charge(2 + len(item))
            return [render(child) for child in item]
        if isinstance(item, dict):
            charge(2 + len(item))
            result = {}
            for key, child in item.items():
                charge(len(key.encode("utf-8")) + 3)
                result[key] = render(child)
            return result
        if not isinstance(item, str):
            charge(len(json.dumps(item, allow_nan=False)))
            return item
        full = TOKEN.fullmatch(item)
        if full and not path:
            original = _resolve_ref(*full.groups(), variables, run_id)
            charge(len(json.dumps(original, ensure_ascii=False, allow_nan=False,
                                  separators=(",", ":")).encode("utf-8")))
            return original
        chunks, cursor = [], 0
        for match in TOKEN.finditer(item):
            literal = item[cursor:match.start()]
            charge(len(literal.encode("utf-8")))
            chunks.append(literal)
            text = scalar_text(_resolve_ref(*match.groups(), variables, run_id))
            raw_size = len(text.encode("utf-8"))
            if raw_size > remaining:
                raise ConfigError("interpolation: expanded value exceeds bounds")
            if path:
                text = quote(text, safe="")
            charge(len(text.encode("utf-8")))
            chunks.append(text)
            cursor = match.end()
        tail = item[cursor:]
        charge(len(tail.encode("utf-8")) + 2)
        chunks.append(tail)
        return "".join(chunks)

    return render(value)


def request_data(spec, step, override, variables, run_id):
    parsed = base_url(override if override is not None else spec.get("base_url"))
    req = step["request"]
    path = resolve(req["path"], variables, run_id, path=True, limit=8194)
    checked_path(path)
    try:
        path.encode("ascii")
    except UnicodeEncodeError:
        raise ConfigError("request.path: non-ASCII text must be URL encoded") from None
    headers = {}
    for group in (spec.get("headers", {}), req.get("headers", {})):
        for name, value in group.items():
            rendered = scalar_text(resolve(value, variables, run_id, limit=8194))
            if (len(rendered) > 8192 or any(ord(c) < 32 or ord(c) == 127 for c in rendered)
                    or any(ord(c) > 255 for c in rendered)):
                raise ConfigError("request.headers: invalid rendered header value")
            headers[name.lower()] = rendered
    fmt = step["expect"]["format"]
    headers.setdefault("accept", {"json": "application/json", "sse": "text/event-stream",
                                  "text": "text/plain", "empty": "*/*"}[fmt])
    body = None
    if "body" in req:
        body = json.dumps(resolve(req["body"], variables, run_id, limit=MAX_REQUEST), ensure_ascii=False, allow_nan=False,
                          separators=(",", ":"))
        if len(body.encode("utf-8")) > MAX_REQUEST:
            raise ConfigError("request.body: exceeds 256 KiB")
        headers.setdefault("content-type", "application/json")
    if len(headers) > 50 or sum(len(k) + len(v) for k, v in headers.items()) > 65_536:
        raise ConfigError("request.headers: exceeds bounds")
    return {
        "scheme": parsed.scheme, "host": parsed.hostname, "port": parsed.port,
        "method": req["method"], "path": path, "headers": headers, "body": body,
        "timeout": step.get("timeout_seconds", spec.get("timeout_seconds", 10)),
        "limit": step.get("max_response_bytes", spec.get("max_response_bytes", 262_144)),
    }
