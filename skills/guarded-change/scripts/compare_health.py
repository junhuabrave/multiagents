#!/usr/bin/env python3
"""
Decide whether a post-change health report represents a regression against the
baseline, under the caller's regression_policy.

Inputs: baseline and post reports are the per-host JSON outputs from a
diagnostic skill (shape defined by `top-process-check`). Each is a directory
of per-host JSON files.

Exit codes:
  0 — no regression; composite may commit.
  10 — regression detected; composite must trigger rollback.
  2 — input error.

Writes a structured decision record to stdout.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path


SEVERITY_ORDER = {"unknown": -1, "ok": 0, "warn": 1, "critical": 2}


def load_reports(dir_path: Path) -> dict[str, dict]:
    reports: dict[str, dict] = {}
    if not dir_path.is_dir():
        raise FileNotFoundError(f"reports dir missing: {dir_path}")
    for f in dir_path.glob("*/top-report.json"):
        host = f.parent.name
        try:
            reports[host] = json.loads(f.read_text())
        except json.JSONDecodeError as e:
            reports[host] = {"host": host, "error": f"malformed: {e}",
                             "severity": "unknown", "alerts": []}
    return reports


def alerts_signature(alerts: list[dict]) -> set[tuple]:
    """A comparable identity for each alert: (type, pid, cmd).
    We ignore `value` so we don't flip-flop on small numeric drift."""
    return {(a.get("type"), a.get("pid"), a.get("cmd")) for a in alerts}


def compare_host(baseline: dict, post: dict, policy: str) -> tuple[bool, str]:
    """Return (is_regression, reason)."""
    b_sev = SEVERITY_ORDER.get(baseline.get("severity", "unknown"), -1)
    p_sev = SEVERITY_ORDER.get(post.get("severity", "unknown"), -1)

    b_alerts = alerts_signature(baseline.get("alerts", []))
    p_alerts = alerts_signature(post.get("alerts", []))
    new_alerts = p_alerts - b_alerts

    if policy == "strict":
        if new_alerts:
            return True, f"new_alerts={sorted(new_alerts)}"
        if p_sev > b_sev:
            return True, f"severity_worsened {baseline.get('severity')} -> {post.get('severity')}"
        return False, "ok"

    if policy == "lenient":
        if p_sev > b_sev:
            return True, f"severity_worsened {baseline.get('severity')} -> {post.get('severity')}"
        # Same severity but more alerts of the same type still counts.
        b_by_type: dict[str, int] = {}
        p_by_type: dict[str, int] = {}
        for a in baseline.get("alerts", []):
            b_by_type[a["type"]] = b_by_type.get(a["type"], 0) + 1
        for a in post.get("alerts", []):
            p_by_type[a["type"]] = p_by_type.get(a["type"], 0) + 1
        worse_types = [t for t, n in p_by_type.items()
                       if n > b_by_type.get(t, 0)]
        if worse_types:
            return True, f"more_alerts_of_type={worse_types}"
        return False, "ok"

    return True, f"unknown_policy={policy}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, help="baseline reports dir")
    ap.add_argument("--post", required=True, help="post-change reports dir")
    ap.add_argument("--policy", default="strict", choices=["strict", "lenient"])
    args = ap.parse_args()

    try:
        baseline = load_reports(Path(args.baseline))
        post = load_reports(Path(args.post))
    except FileNotFoundError as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 2

    # Hosts present in both — these are the ones we can compare.
    hosts = sorted(set(baseline) & set(post))
    # Hosts that disappeared from post are suspicious: a down host post-change
    # is treated as a regression under strict policy.
    missing_in_post = sorted(set(baseline) - set(post))

    per_host_decisions = []
    regressed = False
    for h in hosts:
        is_regression, reason = compare_host(baseline[h], post[h], args.policy)
        per_host_decisions.append({"host": h, "regression": is_regression,
                                   "reason": reason})
        regressed = regressed or is_regression

    if args.policy == "strict" and missing_in_post:
        regressed = True
        for h in missing_in_post:
            per_host_decisions.append({"host": h, "regression": True,
                                       "reason": "host_missing_in_post_check"})

    decision = {
        "policy": args.policy,
        "regression": regressed,
        "hosts_compared": len(hosts),
        "hosts_missing_in_post": missing_in_post,
        "per_host": per_host_decisions,
    }
    print(json.dumps(decision, indent=2))
    return 10 if regressed else 0


if __name__ == "__main__":
    sys.exit(main())
