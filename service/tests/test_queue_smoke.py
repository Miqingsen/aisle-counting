#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from service.tasks.queue_manager import QueueManager


async def main() -> int:
    mgr = QueueManager()
    h_pos = await mgr.add_to_history_queue("queue_history_smoke")
    r_pos = await mgr.add_to_realtime_queue("queue_realtime_smoke")
    stats = mgr.get_queue_stats()
    assert h_pos >= 1, h_pos
    assert r_pos >= 1, r_pos
    assert stats["history_queue_size"] >= 1, stats
    assert stats["realtime_queue_size"] >= 1, stats
    assert mgr.estimate_wait_time(3, "history", 2, 180) == 360
    await mgr.remove_from_history_queue("queue_history_smoke")
    await mgr.remove_from_realtime_queue("queue_realtime_smoke")
    print("queue smoke ok", mgr.get_queue_stats())
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
