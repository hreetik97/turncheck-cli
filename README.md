# Turncheck

**Test what an agent's API actually does, turn by turn.**

Turncheck is a small, dependency-free Python CLI for deterministic, stateful HTTP and Server-Sent Events (SSE) contract checks. It is for the boundary around your agent: sessions, streamed responses, durable history, tenant isolation, and retry behavior. It runs real requests in the order you specify, carries response values into later steps, and stops on the first broken contract.

It is **not** an LLM judge, prompt evaluation framework, browser driver, or load testing tool. There are no model API integrations, telemetry, or runtime Python dependencies.

## What makes it useful

| Problem | Turncheck can verify |
| --- | --- |
| First turn succeeds, but conversation history is wrong | Capture IDs, request history, and assert exact counts and fields |
| An SSE stream appears to finish but has no terminal event | Require exactly one terminal event as the final dispatched event |
| Retrying a request creates duplicate turns or usage | Reuse an idempotency key and compare captured IDs and persisted state |
| An account can read another tenant's conversation | Switch credentials within one scenario and assert denial |
| CI logs contain credentials or customer payloads | Emit only safe identifiers, timings, status codes, and indexed failure codes |

Turncheck does not know your service's persistence or authorization semantics. Your contract must explicitly query the endpoints that represent those properties.

## Install

Python 3.10 or newer. Install the pinned release and try the offline demo:

```sh
python -m pip install https://github.com/hreetik97/turncheck-cli/releases/download/v0.2.0/turncheck_cli-0.2.0-py3-none-any.whl
turncheck demo
```

Or clone the repository and install locally:

```sh
git clone https://github.com/hreetik97/turncheck-cli.git
cd turncheck-cli
python -m venv .venv
. .venv/bin/activate                  # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install .
turncheck --version
```

Run without installing, from the checkout: `PYTHONPATH=src python -m turncheck --help`.

## Try it in one command

After installation, run:

```sh
turncheck demo
```

The demo starts its own disposable, in-memory HTTP fixture on an available
loopback port and runs the real seven-step conversation contract below. It then
deliberately changes the expected durable message count to 99 and demonstrates
that the runner catches the wrong assertion at step 3 and stops. A successful
demo ends with `DEMO PASSED`; the second control's visible `FAIL` is intentional.
Exit 0 means both the seven-step pass and the exact expected failure were observed.
No setup, API keys, model requests, or external network is required. Each run
generates its own synthetic identities, ignores caller credentials, and shuts
down its fixture before returning. No report or state files are left behind.

![Actual Turncheck demo output: seven positive checks pass and the deliberately broken durable-message count fails at step three.](docs/demo.png)

Want to edit the contract and see each request yourself? Follow the manual
example below.

## Try a real seven-step conversation

The included example uses an original, disposable loopback API. It creates a conversation, streams an answer over HTTP SSE, reads its persisted state, replays the exact request, rejects a changed request with that key, rejects a second tenant, and confirms there are no duplicate messages.

**Terminal 1:**

```sh
export ALPHA_TOKEN=alpha-demo-token
export BETA_TOKEN=beta-demo-token
python examples/fixture_server.py
```

**Terminal 2:**

```sh
# These are synthetic fixture credentials, not real account secrets.
export ALPHA_TOKEN=alpha-demo-token
export BETA_TOKEN=beta-demo-token
turncheck validate examples/chat-contract.json
turncheck check examples/chat-contract.json --report report.json
```

A successful run prints a line per real request:

```text
PASS 01 create-conversation HTTP 201 (...)
PASS 02 stream-turn HTTP 200 (...)
PASS 03 persisted-messages HTTP 200 (...)
PASS 04 replay-same-key HTTP 200 (...)
PASS 05 reject-key-conflict HTTP 409 (...)
PASS 06 deny-other-tenant HTTP 404 (...)
PASS 07 confirm-no-duplicate HTTP 200 (...)
PASSED: 7/7 executed steps passed; 0 not run.
```

The fixture is synthetic, in-memory, and loopback-only. Use Ctrl+C to stop it. It is not a production service or an example of production-grade authentication.

## Write your own contract

Each file is strict JSON: unknown fields, duplicate keys, invalid references, and malformed placeholders are rejected. A minimal contract:

```json
{
  "version": 1,
  "id": "health-check",
  "base_url": "https://api.example.com",
  "timeout_seconds": 5,
  "headers": {"Authorization": "Bearer {{env.API_TOKEN}}"},
  "steps": [
    {
      "id": "health",
      "request": {"method": "GET", "path": "/health"},
      "expect": {
        "status": 200,
        "format": "json",
        "assertions": [
          {"pointer": "/json/ready", "op": "eq", "value": true}
        ]
      }
    }
  ]
}
```

Use only an origin and endpoints you are authorized to test, and disposable test identities/data. An ordered contract may create or modify state: Turncheck is not read-only and does not roll back API side effects. There are no automated retries.

### Commands and return codes

```sh
turncheck validate scenario.json
turncheck validate scenario.json --base-url http://127.0.0.1:8765
turncheck check scenario.json --base-url https://your-staging-origin.example
turncheck check scenario.json --json --report report.json --html-report report.html
```

- `demo` runs the bundled offline success and failure controls against a fresh loopback fixture.
- `validate` checks structure and reference order without accessing the network. It permits unset secret environment variables so the contract can be linted even without credentials.
- `check` validates environment values before requesting anything, then executes sequentially.
- `--base-url` overrides the one static origin for all steps.
- `--json` prints the value-free report instead of human-readable output. `--report` also writes a JSON file atomically.
- `--html-report` writes a self-contained, responsive HTML report from the same value-free data. Open the file in a browser or share it as a CI artifact; no server, scripts, remote fonts, or network access are required.
- Exit **0**: success; **1**: API/transport/contract failure; **2**: configuration or report output failure.

HTML reports show overall status, passed/failed/not-run counts, executed step
IDs, HTTP status (or not available), duration, and indexed failure codes.
They intentionally omit every request and response value, including URLs,
headers, payloads, captures, and expected/actual assertion values. Keep
scenario and step IDs public. Reports are generated for passing or failing
contracts; invalid configuration is rejected before requests or report output.
JSON and HTML paths must be distinct from the input and each other. Each file
is replaced atomically on its own; an output error returns exit 2.

A failure reports the step ID, HTTP status if available, and a reason such as `assertion_failed #2`, `status_mismatch`, `sse_terminal`, `timeout`, or `response_too_large`. Assertions and captures are indexed from one.

### Captures and placeholders

- `"capture": {"conversation": "/json/id"}` stores a successful response value in memory.
- `{{var.conversation}}` references a previously captured value.
- `{{env.API_TOKEN}}` reads a nonempty environment variable. Placeholders are expanded only in header values, JSON bodies, and expected assertion values.
- `{{run.id}}` is one UUID generated per execution; combine it with prefixes for unique idempotency keys.
- For a path such as `/conversations/{{var.conversation}}`, captured values are converted to URL-encoded scalars. Environment placeholders in paths are forbidden.
- A placeholder that occupies an entire JSON value retains the captured JSON type. Interpolating into larger strings requires a scalar. Interpolation is one-pass, not recursive.

### Assert actual responses

Assertions use [JSON Pointer (RFC 6901)](https://www.rfc-editor.org/rfc/rfc6901) syntax against the response document.

| Response format | Available document fields |
| --- | --- |
| `json` | `/status`, `/json/...` |
| `sse` | `/status`, `/events/0/event`, `/events/0/data`, `/events/0/json/...` when data is valid JSON |
| `text` | `/status`, `/text` |
| `empty` | `/status`; body must be empty |

| Operator | Meaning |
| --- | --- |
| `eq`, `ne` | Exact JSON value equality/inequality, with type distinctions; missing fields fail both |
| `exists`, `absent` | Pointer resolves or does not resolve; omit `value` |
| `length` | String character count, array length, or object size equals a JSON integer |
| `contains` | Substring, exact array member, or object key |
| `type` | `string`, `integer`, `number` (including integer, not boolean), `boolean`, `object`, `array`, or `null` |

Status must match exactly. JSON response media types are `application/json` or a `+json` subtype, text expects `text/*`, and SSE expects `text/event-stream`. Bodies must use UTF-8.

A missing capture fails the step. Captures are committed only after assertions pass; duplicate capture names and forward references are rejected before any request is sent. The runner stops at the first failed step.

### Finite SSE streams

```json
{
  "status": 200,
  "format": "sse",
  "terminal_event": "done",
  "assertions": [
    {"pointer": "/events/0/event", "op": "eq", "value": "token"}
  ]
}
```

Turncheck parses event framing rather than assuming one HTTP chunk equals one event. Comments, line endings, and multi-line `data` are handled; JSON data is parsed when possible. Exactly one declared terminal event must be the last dispatched event. For a default-event stream with an exact sentinel, use:

```json
{"status": 200, "format": "sse", "terminal_event": "message", "terminal_data": "[DONE]"}
```

Both event name and optional data sentinel are matched exactly. Streams must close the HTTP response after completion. Infinite subscription streams, automatic SSE reconnect, WebSockets, compression decoding, event timing assertions, and tool-call-specific protocols are not supported in this alpha.

For an existing **local OpenAI-compatible chat completions server**, adapt
[`examples/chat-completions-contract.json`](examples/chat-completions-contract.json).
It uses generic loopback, `LOCAL_MODEL` and `LOCAL_API_TOKEN` environment
placeholders and the exact `[DONE]` sentinel, rather than judging generated
text. This template is not a claim of compatibility with every provider; the
included fixture implements its own chat API. Validate the template locally
without issuing a paid or external model request:

```sh
turncheck validate examples/chat-completions-contract.json
```

Read the full [scenario format](docs/scenario.md) for bounds and schema details. A [staging CI guide](https://github.com/hreetik97/turncheck-cli/issues/3) is planned and open to contribution.

## Safe by default, not a sandbox

- Only relative request paths on one static HTTP(S) origin. HTTPS uses default certificate verification. Plain HTTP is permitted only on loopback; redirects are never followed. No implicit cookies or environment proxy use.
- Each HTTP step has a hard worker-process timeout (0.1–120 seconds), including DNS, headers, and body streaming. Process creation and teardown can add scheduler overhead.
- Response bytes are capped (default 256 KiB; hard ceiling 5 MiB). Requests, expanded values, headers, step counts and SSE events are bounded. An oversized or incomplete response fails rather than being silently truncated.
- Reports do not include request/response bodies, URLs, headers, captured values, expected/actual values, or raw transport exception messages. **Scenario/step IDs must be public labels.** Do not put secrets in filenames, literal scenario values, IDs, CLI arguments, or source control. Reports cannot redact output made by your own tested server.
- Environment secrets and captured values are sent to the explicitly configured origin when your templates use them. Treat scenario files as executable contract definitions; review before running.

## Development

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
```

The integration suite starts a real loopback server and invokes the real CLI in subprocesses. It checks a successful stateful workflow alongside intentionally failing controls: incorrect durable count, missing or duplicate terminal events, body/timeout bounds, redirects, malformed JSON, missing fields, and preflight failures. No paid provider or external service is required.

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## Release scope

**v0.2.0 (alpha)** focuses on the reproducible HTTP contract workflow above. It does not generate scenarios automatically, judge model quality, perform concurrency/load testing, manage auth refresh, poll eventually consistent resources, validate OpenAPI, run browsers, or perform rollback. These are separate responsibilities.

Licensed under the [MIT License](LICENSE).
