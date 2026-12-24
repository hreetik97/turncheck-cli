"""Portable, value-free HTML projection of the existing contract report."""

from __future__ import annotations

from html import escape


STYLE = """
:root {
  color-scheme: light;
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  color: #1b2936;
  background: #f2f5f7;
  line-height: 1.55;
  --muted: #415364;
  --border: #c8d3dd;
  --surface: #ffffff;
  --pass-text: #14532d;
  --pass-bg: #dcfce7;
  --fail-text: #881337;
  --fail-bg: #ffe4e6;
}
* { box-sizing: border-box; }
body { margin: 0; }
main { width: min(100%, 74rem); margin: 0 auto; padding: clamp(1rem, 4vw, 3rem); }
h1, h2, p, dl, dd, ol, ul { margin: 0; }
h1 { font-size: clamp(1.8rem, 5vw, 2.7rem); line-height: 1.18; letter-spacing: -.025em; }
h2 { font-size: 1.35rem; }
code { font-family: ui-monospace, "SFMono-Regular", Consolas, monospace; overflow-wrap: anywhere; }
.summary { background: var(--surface); border: 1px solid var(--border); border-radius: 1rem; padding: clamp(1rem, 4vw, 2rem); }
.overline { color: var(--muted); font-size: .8rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; margin-bottom: .65rem; }
.headline { display: flex; flex-wrap: wrap; align-items: center; gap: 1rem; justify-content: space-between; }
.scenario { color: var(--muted); margin-top: .8rem; overflow-wrap: anywhere; }
.badge { display: inline-block; font-weight: 700; border-radius: .45rem; padding: .28rem .65rem; font-size: .88rem; }
.passed { color: var(--pass-text); background: var(--pass-bg); }
.failed { color: var(--fail-text); background: var(--fail-bg); }
.metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .75rem; margin-top: 1.4rem; }
.metrics > div { border: 1px solid var(--border); border-radius: .65rem; background: #f8fafc; padding: .75rem; }
dt { color: var(--muted); font-size: .82rem; font-weight: 650; }
.metrics dd { font-size: 1.65rem; line-height: 1.25; font-weight: 750; font-variant-numeric: tabular-nums; }
section { margin-top: 2rem; }
.section-note { color: var(--muted); margin-top: .25rem; margin-bottom: 1rem; font-size: .92rem; }
.steps { list-style: none; padding: 0; display: grid; gap: .7rem; }
.step { background: var(--surface); border: 1px solid var(--border); border-radius: .8rem; padding: 1rem; }
.step > dl { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(0, .7fr) minmax(0, .7fr) minmax(0, .75fr) minmax(0, 1.5fr); gap: .9rem; }
.step dd { margin-top: .2rem; overflow-wrap: anywhere; }
.step-id { font-weight: 700; }
.step-index { color: var(--muted); margin-right: .35rem; font-variant-numeric: tabular-nums; }
.number { font-variant-numeric: tabular-nums; }
.failure-list { padding-left: 1.15rem; }
.failure-list li + li { margin-top: .35rem; }
.failure-position { display: block; color: var(--muted); font-size: .85rem; }
footer { color: var(--muted); font-size: .85rem; margin-top: 1.75rem; }
@media (max-width: 46rem) {
  .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .step > dl { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .8rem; }
  .step-name, .failure-field { grid-column: 1 / -1; }
}
@media print {
  :root { background: #fff; }
  main { width: 100%; padding: 0; }
  .step, .summary { break-inside: avoid; }
}
"""


def _text(value):
    return escape(str(value), quote=True)


def _failure_list(failures):
    if not failures:
        return "None"
    entries = []
    for failure in failures:
        location = ""
        for kind in ("assertion", "capture"):
            if kind in failure:
                location = f'<span class="failure-position">{kind} #{_text(failure[kind])}</span>'
                break
        entries.append(f'<li><code>{_text(failure["code"])}</code>{location}</li>')
    return '<ul class="failure-list">' + "".join(entries) + "</ul>"


def _step(step):
    passed = step["status"] == "passed"
    badge, label = ("passed", "Passed") if passed else ("failed", "Failed")
    http = _text(step["http_status"]) if "http_status" in step else "Not available"
    index = f'{step["index"]:02d}'
    return f"""
      <li class="step">
        <dl>
          <div class="step-name">
            <dt>Step</dt>
            <dd class="step-id"><span class="step-index">{_text(index)}</span><code>{_text(step["id"])}</code></dd>
          </div>
          <div><dt>Status</dt><dd><span class="badge {badge}">{label}</span></dd></div>
          <div><dt>HTTP status</dt><dd class="number">{http}</dd></div>
          <div><dt>Duration</dt><dd class="number">{_text(step["duration_ms"])} ms</dd></div>
          <div class="failure-field"><dt>Failures</dt><dd>{_failure_list(step["failures"])}</dd></div>
        </dl>
      </li>"""


def render_html(report):
    """Render only public IDs, status, counts, timings and indexed failure codes."""
    steps = report["steps"]
    passed_count = sum(step["status"] == "passed" for step in steps)
    failed_count = len(steps) - passed_count
    remaining = report["remaining_steps"]
    total = len(steps) + remaining
    scenario = _text(report["scenario"])
    badge, label = ("passed", "Passed") if report["status"] == "passed" else ("failed", "Failed")
    rows = "".join(_step(step) for step in steps)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; connect-src 'none'">
  <title>Turncheck report: {scenario}</title>
  <style>{STYLE}</style>
</head>
<body>
<main>
  <header class="summary">
    <p class="overline">Turncheck · Contract report</p>
    <div class="headline">
      <h1>Contract check report</h1>
      <p class="badge {badge}">Overall status: {label}</p>
    </div>
    <p class="scenario">Scenario: <code>{scenario}</code></p>
    <dl class="metrics" aria-label="Step counts">
      <div><dt>Passed</dt><dd>{_text(passed_count)}</dd></div>
      <div><dt>Failed</dt><dd>{_text(failed_count)}</dd></div>
      <div><dt>Not run</dt><dd>{_text(remaining)}</dd></div>
      <div><dt>Total steps</dt><dd>{_text(total)}</dd></div>
    </dl>
  </header>
  <section aria-labelledby="steps-title">
    <h2 id="steps-title">Executed steps</h2>
    <p class="section-note">{_text(len(steps))} of {_text(total)} steps executed. Failure locations use one-based assertion or capture indices.</p>
    <ol class="steps" role="list">
      {rows}
    </ol>
  </section>
  <footer>Execution stops at the first failed step. Unexecuted steps are counted above. This value-free report contains no request or response contents.</footer>
</main>
</body>
</html>
"""
