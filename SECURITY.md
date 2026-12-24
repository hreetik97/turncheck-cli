# Security policy

Turncheck is an active HTTP client. Running a scenario can create or change state. Test only origins, credentials, and data you have permission to use, preferably disposable local or staging systems.

## Reporting a vulnerability

For a vulnerability such as credential disclosure, request-origin bypass, timeout or response-bound bypass, or unsafe file handling, use a private vulnerability report in the repository's Security tab when available. Please include a minimal synthetic reproduction, affected version, observed impact, and suggested mitigation if known. Do not include real credentials, customer payloads, or unapproved service URLs. If private reporting is unavailable, open a minimal issue requesting a private channel without publishing exploit details.

The current supported release line is 0.2.x while the project is in alpha. This is not a promise of a fixed response time or a security certification.

## Security boundaries

- One explicitly chosen static origin per scenario, normal TLS verification, no redirects or proxy discovery. Plain HTTP is loopback-only.
- Secrets are supplied through nonempty environment placeholders; report output omits URLs, headers, bodies, captured and assertion values, and raw transport errors. Keep labels and file paths non-sensitive. The static HTML report renders only that same value-free report, escapes public identifiers, has no scripts or external assets, and disables network loading via a restrictive content security policy. JSON/HTML outputs are checked for conflicts with the scenario and each other before HTTP execution.
- Subprocess deadlines and response limits reduce resource exhaustion; the runner is not a sandbox for untrusted scenarios or a protection against malicious local code/operating systems. Review all API paths and bodies before execution.
- The fixture server is deliberately synthetic and only binds to loopback. Never expose it as a real service. The one-command demo uses an ephemeral loopback port, generated identities, and in-memory state, without reading caller credentials or writing state files.
- No telemetry or model provider credentials are collected by Turncheck.
