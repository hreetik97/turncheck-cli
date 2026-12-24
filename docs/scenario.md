# Scenario format v1

Scenario files are JSON objects. Unknown keys are errors. All structural fields are validated before the first request; runtime capture values are checked as they are resolved.

## Top-level fields

| Field | Required | Type / default |
| --- | --- | --- |
| `version` | yes | Integer `1` |
| `id` | yes | Public ID: lowercase letter followed by lowercase letters, digits, underscores or hyphens, 1–64 characters |
| `base_url` | unless CLI override used | HTTP(S) origin without userinfo, path (other than a trailing slash), query or fragment. HTTP only on loopback |
| `timeout_seconds` | no | Number 0.1–120, default 10 |
| `max_response_bytes` | no | Integer 1–5,242,880, default 262,144 |
| `headers` | no | Object of header names to string templates |
| `steps` | yes | Array of 1–100 ordered steps |

The scenario file itself is capped at 1 MiB. JSON numbers must be finite; integer literals allow at most 1,024 digits.

## Step

```json
{
  "id": "stream-turn",
  "timeout_seconds": 10,
  "max_response_bytes": 65536,
  "request": {
    "method": "POST",
    "path": "/v1/conversations/{{var.conversation}}/messages",
    "headers": {"Idempotency-Key": "check-{{run.id}}"},
    "body": {"content": "hello"}
  },
  "expect": {
    "status": 200,
    "format": "sse",
    "terminal_event": "done",
    "assertions": [
      {"pointer": "/events/1/json/turn_id", "op": "type", "value": "string"}
    ]
  },
  "capture": {"turn": "/events/1/json/turn_id"}
}
```

`id`, `request`, `expect` are required; optional per-step limits override defaults within hard ceilings. IDs must be distinct. Capture names use ASCII letters/numbers/underscore and begin with a letter or underscore (max 128 characters); names are unique for the entire scenario.

### Request

Required: `method` and `path`. Methods: GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS. The path starts with exactly one slash; query strings are permitted, fragments/absolute URLs/backslashes/controls are forbidden. Encode literal non-ASCII path text before use. Captured scalars substituted into paths are percent-encoded.

Optional: `headers` and `body`. A body is a JSON value and is serialized to UTF-8 JSON with the default content type unless overridden. Header names are case-insensitive; step headers override scenario headers. Hop-by-hop, Host, Content-Length and Proxy-* headers are forbidden. Default Accept matches the response format. Headers are capped at 50 entries, 8,192 characters per value, 64 KiB total; rendered paths at 8,192 characters and JSON request bodies at 256 KiB. Interpolation is separately bounded to prevent repeated expansion of large captured values.

### Expect

Required: integer `status` (100–599) and `format` (json, sse, text, empty).

Optional: `assertions` (at most 100). Each requires `pointer` (RFC 6901: `~0` escapes tilde and `~1` slash) and `op`. All except exists/absent require `value`. Missing paths fail all operators except absent. Expected values may use placeholders available before this step. The empty pointer addresses the whole response document. Array indexes are zero-based; no JSONPath, regex or code execution.

For SSE, `terminal_event` is required (case-sensitive, 1–128 characters); `terminal_data` optionally specifies the exact joined SSE data string (at most 4,096 characters). Without data, all events with the specified name count as terminal; with data, only an event matching both counts. Exactly one matching event must appear last. Data fields are joined with a newline; valid JSON is additionally exposed as `json`. EOF with an incomplete data event fails; maximum 10,000 dispatched events. The stream must be finite (a server that sends a terminal event and then never finishes the response times out).

### Capture

Optional object mapping unique variable names to response pointers (at most 50 per step). Only after a successful response and assertions are captures made available to later steps. Capture does not expose data in the report. Missing values fail; actual JSON null is a valid value.

## Reports

```json
{
  "version": 1,
  "scenario": "example",
  "status": "failed",
  "steps": [
    {"index": 1, "id": "health", "status": "failed",
     "failures": [{"code": "assertion_failed", "assertion": 1}],
     "http_status": 200, "duration_ms": 82}
  ],
  "remaining_steps": 2
}
```

Status is passed/failed, HTTP status is omitted on transport errors. Failure codes and one-based assertion/capture positions locate a contract problem without leaking request data, response content, or secrets. Reports contain no observed values beyond HTTP status, timings and public IDs. CLI exit codes remain the authoritative success/failure signal.


### Portable HTML report

Use `turncheck check scenario.json --html-report report.html` to write an
offline HTML projection of the same report. It includes overall status, pass,
fail and not-run counts, and executed step rows with public step ID, HTTP
status (or not available), duration, failure codes and one-based assertion or
capture indices. It is responsive, keyboard-readable, and uses local inline
styles only. No scripts, external assets, payloads, URLs, headers, observed
values, expected values, or raw errors are embedded.

`--html-report` and `--report` can be used together with either stdout format.
All destinations must be distinct from the input scenario and from each other,
including resolved paths and existing file aliases. Parent directories must
exist. Obvious destination conflicts and invalid locations are rejected before
HTTP execution. Each report file is individually replaced atomically; if an
I/O error occurs after execution, the command returns 2 and another requested
report may already have been written. Keep all scenario/step IDs public.
