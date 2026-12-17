# Network Cutover Recovery Options

[![Tests](https://github.com/iamsamrz/network-cutover-recovery-options/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/iamsamrz/network-cutover-recovery-options/actions/workflows/tests.yml)
[![Latest release](https://img.shields.io/github/v/release/iamsamrz/network-cutover-recovery-options)](https://github.com/iamsamrz/network-cutover-recovery-options/releases/latest)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue)](#quick-start)
[![Coverage](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fiamsamrz%2Fnetwork-cutover-recovery-options%2Fcoverage-badge%2Fcoverage-badge.json)](https://github.com/iamsamrz/network-cutover-recovery-options/actions/workflows/tests.yml)

Compare ways to recover time during a network cutover without dropping required checks. The offline CLI reads the original plan, a Progress Guard report, and approved alternatives. It exports a Markdown comparison or JSON projections.

## Quick start

Use Python 3.9 or later from the repository root. The CLI uses the standard library.

```sh
python3 recovery_options.py --plan examples/plan.json --progress examples/progress-report.json \
  --options examples/options.json --format markdown
```

In the fictional two-site case, Site B’s late uplink pushes joint validation past the rollback cutoff. At the 11:20 p.m. snapshot, the latest rollback start is **11:45 p.m.** (local time, UTC−05:00).

| Option | Projected finish | Result |
| --- | --- | --- |
| Continue as planned | 11:50 p.m. | Five-minute shortfall |
| Run both required validations in parallel | 11:45 p.m. | Exact fit, zero slack |
| Skip the Site B routing-neighbor check | — | Ineligible |

Use `--format json` for signed rollback slack, lane start and finish times, and downstream finish changes. Output times use UTC.

## Inputs and evaluation rules

- Supply the original Change Window Planner plan and its matching [Progress Guard](https://github.com/iamsamrz/network-cutover-progress-guard) JSON report.
- The options file maps task IDs to required check names in `required_checks`. Each option identifies one target task and defines independent parallel lanes with durations and check names. Use procedures already approved for parallel execution.
- Each option keeps all required checks, and targets a queued task. Running and completed tasks retain their reported times. A queued task that follows the alternative still waits for every dependency.
- The latest rollback start comes from the plan’s cutoff. The report gives the time remaining from the snapshot. Exit 0 means comparison completed even if the current schedule has a shortfall. Invalid inputs exit 2.

CI regenerates the two-site shortfall report from the pinned v1.0.0 Progress Guard. See the [changelog](CHANGELOG.md) and [contribution guide](CONTRIBUTING.md).
