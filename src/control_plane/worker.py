"""
Temporal worker entry point — stub.

In Phase 1 this script connects to Temporal, registers ExecuteSkill and
ExecuteComposite workflows, registers the activities (ansible_check,
ansible_apply, verify_wave, ansible_rollback, write_audit, etc.), and
runs the worker loop.

Until Phase 1 is done, this script prints a helpful message and exits.
"""
from __future__ import annotations

import asyncio
import os
import sys


async def main() -> None:
    host = os.environ.get("TEMPORAL_HOST", "localhost:7233")
    ns = os.environ.get("TEMPORAL_NAMESPACE", "default")
    tq = os.environ.get("TEMPORAL_TASK_QUEUE", "cowork-integration")

    print("--------------------------------------------------")
    print("  Temporal worker stub")
    print(f"    host      = {host}")
    print(f"    namespace = {ns}")
    print(f"    task queue= {tq}")
    print("--------------------------------------------------")
    print()
    print("  This is a Phase-1 placeholder. Implement in this order:")
    print("    1. Define ExecuteSkill workflow in workflows.py")
    print("    2. Implement activities (ansible_check, ansible_apply,")
    print("       verify_wave, ansible_rollback) in activities.py")
    print("    3. Register them with the Temporal client here")
    print("    4. Replace this print with a real worker.run() loop")
    print()
    print("  See docs/agent-automation-implementation.md §5 for the")
    print("  reference workflow shape.")
    sys.exit(0)


if __name__ == "__main__":
    asyncio.run(main())
