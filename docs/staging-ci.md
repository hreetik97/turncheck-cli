# Check a staging agent in GitHub Actions

**Test requests can modify state.** The [chat contract](../examples/chat-contract.json)
creates a conversation and posts messages. Use two disposable staging tenants,
synthetic input and short-lived credentials. Disable external side effects such
as notifications. Turncheck stops at the first failure and performs no rollback.
Arrange tenant cleanup even when the job fails.

## Prepare the contract

1. Copy the chat contract to `examples/chat-contract.json` in your application
   repository. Adapt the paths, captures, status codes and SSE events to your
   API using the [scenario reference](scenario.md). Replace the fixture's
   exact reply with a stable assertion such as a string type check if the
   agent's wording varies. Use public scenario and step IDs in reports.
2. Give each independent write its own idempotency key where supported.
   For example, use `create-{{run.id}}` for creation and `check-{{run.id}}`
   for the turn. Reuse the turn key and body to verify replay returns the
   same turn ID. Change only the body to test conflict handling. Read history
   again to check that neither request duplicated the turn. A new run gets
   a new key, so rerunning the job can create more data.
3. Create a GitHub environment named `staging`. Restrict deployments to
   trusted branches. Set its variable `STAGING_ORIGIN` to the approved HTTPS
   origin (scheme and host, optional port, no path or credentials). Add
   environment secrets `ALPHA_TOKEN` and `BETA_TOKEN` for the owner and the
   unrelated tenant respectively. Review changes to the workflow and scenario
   before granting access. Both can determine where credentials are sent.

## Run after deployment

Save this as `.github/workflows/staging-contract.yml` on the default branch.
Run it manually from Actions after staging is ready. In an existing deployment
workflow, copy the job under `jobs` and add `needs: deploy` using your actual
deployment job ID. Keep it off untrusted pull requests.

```yaml
name: Staging contract
on:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  contract:
    runs-on: ubuntu-latest
    environment: staging
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install Turncheck v0.2.0
        run: python -m pip install https://github.com/hreetik97/turncheck-cli/releases/download/v0.2.0/turncheck_cli-0.2.0-py3-none-any.whl
      - name: Check staging
        env:
          STAGING_ORIGIN: ${{ vars.STAGING_ORIGIN }}
          ALPHA_TOKEN: ${{ secrets.ALPHA_TOKEN }}
          BETA_TOKEN: ${{ secrets.BETA_TOKEN }}
        run: |
          turncheck check examples/chat-contract.json \
            --base-url "${STAGING_ORIGIN:?Set STAGING_ORIGIN}" \
            --report "$RUNNER_TEMP/contract.json" \
            --html-report "$RUNNER_TEMP/contract.html"
      - name: Upload redacted reports
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: staging-contract
          path: |
            ${{ runner.temp }}/contract.json
            ${{ runner.temp }}/contract.html
          if-no-files-found: warn
          retention-days: 7
```

The origin override replaces the fixture address. An empty variable stops the
shell before Turncheck starts. The upload runs even if the check fails, and
the failed step still fails the job. Download **staging-contract** from the
run summary and open the HTML locally or process the JSON. Both omit headers,
URLs, bodies and captured values. Keep raw server logs out of the artifact.

## Diagnose a failed run

| Turncheck exit | What to check |
| --- | --- |
| 0 | All configured steps passed. |
| 1 | Find the first failed step in the report. Later steps were skipped. |
| 2 | Read the configuration or output error. Check the scenario schema, secret names and writable, distinct report paths. Invalid configuration produces no reports. A write error can leave one report after requests already ran. |

- **status_mismatch** — Check the route and expected status. For 401, verify
  token expiry and scope. If the other tenant can read the owner's history,
  confirm the tokens belong to different tenants and investigate isolation.
- **assertion_failed #2** — Count from one in the failed step's assertions.
  Check the second pointer, value type and event order against synthetic data.
- **sse_terminal** — Compare the final event name and optional data sentinel
  exactly. For a timeout, check that the gateway flushes events and the
  server closes the response after completion.
- **response_too_large** — Check for unexpected output or a runaway stream
  before increasing `max_response_bytes`.
