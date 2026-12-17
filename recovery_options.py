"""Compare offline recovery options against a cutover's rollback cutoff."""

import argparse
from datetime import datetime, timedelta, timezone
from graphlib import CycleError, TopologicalSorter
from html import escape
import json
from pathlib import Path
import sys


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamps must include a UTC offset")
    result = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if result.utcoffset() is None:
        raise ValueError("timestamps must include a UTC offset")
    return result.astimezone(timezone.utc)


def minutes(value):
    if type(value) is not int or value <= 0:
        raise ValueError("durations must be positive whole minutes")
    return timedelta(minutes=value)


def unique_keys(pairs):
    document = {}
    for key, value in pairs:
        if key in document:
            raise ValueError(f"duplicate JSON key: {key}")
        document[key] = value
    return document


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def named(records, label):
    if not isinstance(records, list) or not records:
        raise ValueError(f"{label} must be a nonempty list")
    result = {}
    for record in records:
        name = record["id"]
        if not isinstance(name, str) or not name.strip() or name in result:
            raise ValueError(f"{label} must have unique nonblank IDs")
        result[name] = record
    return result


def check_names(values):
    if not isinstance(values, list) or any(not isinstance(name, str) or not name.strip() for name in values):
        raise ValueError("checks must be a list of nonblank names")
    if len(values) != len(set(values)):
        raise ValueError("check names must be unique within a procedure")
    return set(values)


def project(order, graph, durations, fixed, now):
    rows = {}
    for name in order:
        if name in fixed:
            rows[name] = fixed[name]
        else:
            start = max([now, *(rows[parent][1] for parent in graph[name])])
            rows[name] = (start, start + durations[name])
    return rows


def score(rows, deadline):
    finish = max(end for _, end in rows.values())
    slack = (deadline - finish).total_seconds()
    return {"status": "shortfall" if slack < 0 else "exact_fit" if slack == 0 else "fits",
            "projected_finish": finish.isoformat(), "rollback_slack_seconds": slack}


def assess(plan, progress, alternatives):
    tasks = named(plan["tasks"], "plan tasks")
    graph = {name: row["depends_on"] for name, row in tasks.items()}
    for dependencies in graph.values():
        if not isinstance(dependencies, list) or any(not isinstance(dep, str) or dep not in graph
                                                      for dep in dependencies):
            raise ValueError("task dependencies must reference plan task IDs")
    durations = {name: minutes(row["minutes"]) for name, row in tasks.items()}
    order = list(TopologicalSorter(graph).static_order())
    observed_at = timestamp(progress["observed_at"])
    deadline = timestamp(progress["rollback_deadline"])
    if deadline != timestamp(plan["window_end"]) - minutes(plan["rollback_minutes"]) - minutes(plan["verification_minutes"]):
        raise ValueError("progress cutoff disagrees with the plan's rollback allowance")
    progress_rows = named(progress["timeline"], "progress tasks")
    if progress_rows.keys() != tasks.keys():
        raise ValueError("progress tasks do not match the plan")
    times, fixed = {}, {}
    for name, row in progress_rows.items():
        start, finish = timestamp(row["start"]), timestamp(row["finish"])
        status = row["status"]
        if finish <= start or status not in ("queued", "running", "completed"):
            raise ValueError(f"{name}: invalid progress times or status")
        times[name] = (start, finish)
        if status != "queued":
            fixed[name] = times[name]
            if start > observed_at or (status == "completed" and finish > observed_at) or (
                status == "running" and finish < observed_at
            ):
                raise ValueError(f"{name}: status conflicts with its recorded times")
    for name, (start, _) in fixed.items():
        if any(progress_rows[parent]["status"] != "completed" or times[parent][1] > start
               for parent in graph[name]):
            raise ValueError(f"{name}: started before a dependency completed")
    baseline = project(order, graph, durations, fixed, observed_at)
    if baseline != times:
        raise ValueError("queued task projections disagree with progress or plan dependencies")
    current = score(baseline, deadline)
    expected_status = {"shortfall": "at_risk", "exact_fit": "zero_slack", "fits": "on_track"}[current["status"]]
    if (timestamp(progress["projected_finish"]) != timestamp(current["projected_finish"])
            or type(progress["rollback_slack_seconds"]) not in (int, float)
            or progress["rollback_slack_seconds"] != current["rollback_slack_seconds"]
            or progress["status"] != expected_status):
        raise ValueError("progress finish or rollback slack is inconsistent")

    required = alternatives["required_checks"]
    if not isinstance(required, dict) or any(name not in tasks for name in required):
        raise ValueError("required checks must map plan task IDs to check lists")
    required = {name: check_names(checks) for name, checks in required.items()}

    options = []
    for name, option in named(alternatives["options"], "recovery options").items():
        target = option["task"]
        if target not in required:
            raise ValueError("each option must target a task with declared required checks")
        lanes = named(option["lanes"], "parallel lanes")
        checks = check_names([check for lane in lanes.values() for check in
                              sorted(check_names(lane["checks"]))])
        lane_durations = {key: minutes(lane["minutes"]) for key, lane in lanes.items()}
        missing = sorted(required[target] - checks)
        entry = {"id": name, "task": target}
        if target in fixed or missing:
            entry.update(status="ineligible", missing_checks=missing, task_already_started=target in fixed)
        else:
            revised = {**durations, target: max(lane_durations.values())}
            rows = project(order, graph, revised, fixed, observed_at)
            starts = rows[target][0]
            entry.update(score(rows, deadline))
            entry["parallel_lanes"] = [
                {"id": lane, "start": starts.isoformat(), "finish": (starts + duration).isoformat()}
                for lane, duration in lane_durations.items()
            ]
            entry["changed_finishes"] = [
                {"task": task, "before": baseline[task][1].isoformat(), "after": rows[task][1].isoformat()}
                for task in order if baseline[task][1] != rows[task][1]
            ]
        options.append(entry)

    return {
        "observed_at": observed_at.isoformat(), "latest_rollback_start": deadline.isoformat(),
        "seconds_until_latest_rollback_start": (deadline - observed_at).total_seconds(),
        "current": current, "options": options,
    }


def markdown_text(value):
    return "".join("\\" + char if char in "\\`*_{}[]~|" else char
                   for char in escape(" ".join(value.split()), quote=False))


def markdown(report):
    current = report["current"]
    lines = [
        "# Cutover recovery options", "",
        f"- Latest rollback start: **{report['latest_rollback_start']}**",
        f"- Seconds until latest rollback start: {report['seconds_until_latest_rollback_start']:g}",
        f"- Current projected finish: {current['projected_finish']}",
        f"- Current rollback slack in seconds: {current['rollback_slack_seconds']:g}",
    ]
    for option in report["options"]:
        status = option["status"].replace("_", " ").upper()
        lines.extend(["", f"## {markdown_text(option['id'])} · {status}", ""])
        if option["status"] == "ineligible":
            if option["task_already_started"]:
                lines.append("- The target task has already started.")
            for check in option["missing_checks"]:
                lines.append(f"- Missing required check: {markdown_text(check)}")
        else:
            lines.extend([
                f"- Projected finish: {option['projected_finish']}",
                f"- Rollback slack in seconds: {option['rollback_slack_seconds']:g}",
            ])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "progress", "options"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    args = parser.parse_args(argv)
    try:
        report = assess(read_json(args.plan), read_json(args.progress), read_json(args.options))
    except CycleError:
        print("Invalid recovery input: task dependencies contain a cycle", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        print(f"Invalid recovery input: {exc}", file=sys.stderr)
        return 2
    print(markdown(report) if args.format == "markdown" else json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
