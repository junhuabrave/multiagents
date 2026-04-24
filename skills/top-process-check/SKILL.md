# Top process check (diagnostic)

## Intent
Run `/usr/bin/top` on each target host, collect the five highest-CPU and five
highest-memory processes, and emit a structured report. Raise an alert when any
sampled process exceeds the CPU or memory threshold.

This is a **diagnostic skill** — it reads state and produces structured output.
It does not mutate anything on the host. No rollback applies.

## Inputs
- `cpu_threshold_pct` (number, optional, default 20.0): alert if any of the top
  processes exceeds this fraction of a single CPU (top's `%CPU` field — note
  this can exceed 100% on multi-core).
- `mem_threshold_pct` (number, optional, default 50.0): alert if any of the top
  processes exceeds this fraction of host memory (top's `%MEM` field).
- `sample_count` (integer, optional, default 1): how many top snapshots to take;
  results are averaged. Set to 3 to reduce noise for spike detection.

## Preconditions
- `/usr/bin/top` exists and is executable.
- Host has at least 64 MB of writable /var/audit.

## Apply plan
1. Invoke `/usr/bin/top -bn{{ sample_count }} -w512`.
2. Parse each sample's process table.
3. Average CPU% and MEM% across samples per process.
4. Sort; pick top 5 by CPU, top 5 by MEM.
5. Compare against thresholds, emit alerts list.
6. Write structured JSON per host to the audit store.
7. Aggregate results across the wave; return summary to caller.

## Output shape (per host)
```json
{
  "host": "web-eu-03",
  "captured_at": "2026-04-23T10:15:32Z",
  "sample_count": 1,
  "top_cpu": [{"pid": "1234", "user": "app", "cpu": 87.3, "mem": 4.1,
               "cmd": "python worker.py"}, ...],
  "top_mem": [{"pid": "9876", "user": "pg", "cpu": 1.2, "mem": 68.7,
               "cmd": "postgres: writer"}, ...],
  "alerts": [
    {"type": "cpu_high", "threshold": 20.0, "pid": "1234", "value": 87.3,
     "cmd": "python worker.py"},
    {"type": "mem_high", "threshold": 50.0, "pid": "9876", "value": 68.7,
     "cmd": "postgres: writer"}
  ],
  "severity": "critical"
}
```

## Verify
The skill's own output IS its verification — a well-formed JSON report with
`severity` in {ok, warn, critical}. A run that fails to parse `top` output
or fails to write the report is considered failed.

## Rollback
Not applicable. Diagnostic skills are read-only.

## Notes for the agent
- This skill is idempotent and side-effect-free — safe to run on any cadence,
  any host, without approval even in prod.
- Alerts from this skill are a year-2 vision hook: they can become triggers
  for remediation skills (restart-service, rotate-worker-pool) via the
  proactive agent. In the near term, alerts are surfaced to operators only.
- Do not use this skill as a substitute for real observability. It is a
  point-in-time snapshot; sustained telemetry belongs in Prometheus/Datadog.
