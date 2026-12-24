# Changelog

## 0.2.0

- Portable static HTML reports via `turncheck check --html-report report.html`, with responsive value-free summaries and indexed failures, atomic writes, and report-path collision checks.

- One-command offline `turncheck demo` runs a real seven-step chat contract plus an expected failing control, with per-run synthetic identities and automatic fixture teardown.

- Documented one-command demo and included actual local demo output in the README.

## 0.1.0

- Strict JSON scenario format v1 and ordered direct HTTP contract execution.
- JSON Pointer assertions, response captures, environment placeholders, and unique run IDs.
- Finite SSE framing, terminal event and optional data sentinel checks.
- Same-origin requests without redirect following, loopback-only plaintext, total request deadline, and bounded responses.
- Value-free CLI and JSON report output; fail-fast execution and meaningful exit codes.
- Original local chat API fixture and real CLI integration checks for success and failure.
