# Contributing

Contributions should keep Turncheck focused: small deterministic contract checks, real HTTP behavior, reproducible failure evidence, safe defaults, and no mandatory runtime dependencies.

1. Open an issue or discussion explaining the problem and the smallest useful scope.
2. Reproduce it with a disposable local fixture, not production credentials or customer data.
3. Make a focused change. Keep scenario v1 backwards-compatible unless a versioned breaking change is justified.
4. Run the real CLI integration suite from the repository root:

   ```sh
   PYTHONPATH=src python -m unittest discover -s tests -v
   ```

5. Add a real HTTP regression control for new network-facing behavior. Deliberately verify the negative case, not only the happy path.
6. Update schema/help/example docs and describe what was not tested.

Avoid new dependencies and abstractions unless there is a clear benefit. Redact all tokens, payloads, customer names, and internal service URLs from issues and example scenarios. For a security issue follow the private reporting guidance in SECURITY.md rather than posting an exploit publicly.

There is no contribution agreement beyond submitting your own work under the project's MIT license. Do not submit code you lack the rights to share.

The demo reuses the teaching fixture and ships its own copy of the editable
example contract. Keep `examples/chat-contract.json` and
`src/turncheck/_demo_contract.json` identical; an integration check enforces this.
