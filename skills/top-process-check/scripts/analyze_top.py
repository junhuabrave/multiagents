#!/usr/bin/env python3
"""
Parse `top -bn{N} -w512` output from stdin, compute top-5 CPU and top-5 MEM
processes averaged across samples, emit structured JSON to stdout.

`top`'s batch output separates samples by a line starting with "top - ".
Each sample has a process table starting with a line whose first column is 'PID'.
"""
import sys
import json
import socket
import datetime
import argparse
from collections import defaultdict


def parse_samples(text: str) -> list[list[dict]]:
    """Return a list of samples; each sample is a list of process dicts."""
    samples: list[list[dict]] = []
    current: list[dict] = []
    in_table = False

    for line in text.splitlines():
        stripped = line.strip()

        # New sample delimiter: "top - 10:15:32 up 5 days, ..."
        if stripped.startswith("top - "):
            if current:
                samples.append(current)
                current = []
            in_table = False
            continue

        if not in_table:
            # Process table header: starts with 'PID'
            if stripped.startswith("PID"):
                in_table = True
            continue

        parts = line.split(None, 11)
        if len(parts) < 12:
            continue
        pid, user, _pr, _ni, _virt, _res, _shr, _s, cpu, mem, _time, cmd = parts
        try:
            cpu_f = float(cpu)
            mem_f = float(mem)
        except ValueError:
            continue
        current.append({
            "pid": pid,
            "user": user,
            "cpu": cpu_f,
            "mem": mem_f,
            "cmd": cmd.strip(),
        })

    if current:
        samples.append(current)
    return samples


def average_across_samples(samples: list[list[dict]]) -> list[dict]:
    """Average cpu/mem per (pid, cmd) across samples. Processes that only
    appear in some samples are averaged over the samples they appear in."""
    agg: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"cpu_sum": 0.0, "mem_sum": 0.0, "count": 0,
                 "user": "", "cmd": ""})
    for sample in samples:
        for p in sample:
            key = (p["pid"], p["cmd"])
            a = agg[key]
            a["cpu_sum"] += p["cpu"]
            a["mem_sum"] += p["mem"]
            a["count"] += 1
            a["user"] = p["user"]
            a["cmd"] = p["cmd"]

    out = []
    for (pid, _), a in agg.items():
        n = a["count"]
        out.append({
            "pid": pid,
            "user": a["user"],
            "cpu": round(a["cpu_sum"] / n, 2),
            "mem": round(a["mem_sum"] / n, 2),
            "cmd": a["cmd"],
            "samples_seen": n,
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cpu-threshold", type=float, default=20.0)
    ap.add_argument("--mem-threshold", type=float, default=50.0)
    args = ap.parse_args()

    raw = sys.stdin.read()
    samples = parse_samples(raw)
    if not samples:
        print(json.dumps({
            "host": socket.gethostname(),
            "error": "no_samples_parsed",
            "severity": "unknown",
        }))
        return 1

    procs = average_across_samples(samples)
    top_cpu = sorted(procs, key=lambda p: p["cpu"], reverse=True)[:5]
    top_mem = sorted(procs, key=lambda p: p["mem"], reverse=True)[:5]

    alerts = []
    for p in top_cpu:
        if p["cpu"] >= args.cpu_threshold:
            alerts.append({
                "type": "cpu_high",
                "threshold": args.cpu_threshold,
                "pid": p["pid"], "user": p["user"],
                "value": p["cpu"], "cmd": p["cmd"],
            })
    for p in top_mem:
        if p["mem"] >= args.mem_threshold:
            alerts.append({
                "type": "mem_high",
                "threshold": args.mem_threshold,
                "pid": p["pid"], "user": p["user"],
                "value": p["mem"], "cmd": p["cmd"],
            })

    severity = "ok"
    if any(a["type"] == "mem_high" for a in alerts):
        severity = "critical"
    elif any(a["type"] == "cpu_high" for a in alerts):
        severity = "warn"

    report = {
        "host": socket.gethostname(),
        "captured_at": datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "sample_count": len(samples),
        "top_cpu": top_cpu,
        "top_mem": top_mem,
        "alerts": alerts,
        "severity": severity,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
