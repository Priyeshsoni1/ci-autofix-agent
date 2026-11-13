"""Long-running worker for local / self-hosted use (docker-compose ``worker`` service).

On Vercel there is no long-running process: incidents are advanced by the
dashboard, by ``POST /api/worker/drain`` (GitHub Actions cron) or both.
"""

from __future__ import annotations

import asyncio
import logging

from app.agents.runtime import run_slice
from app.config import get_settings
from app.db.base import init_db
from app.queue import get_queue

log = logging.getLogger("worker")


async def main() -> None:
    logging.basicConfig(level=get_settings().log_level, format="%(asctime)s %(levelname)s worker: %(message)s")
    await init_db()
    queue = get_queue()
    log.info("worker started (queue=%s)", getattr(queue, "backend", "?"))
    while True:
        try:
            incident_id = await queue.dequeue()
            if not incident_id:
                await asyncio.sleep(2)
                continue
            log.info("processing %s", incident_id)
            result = await run_slice(incident_id, budget=1800)
            log.info("result %s", result)
            if result.get("status") == "busy":
                await queue.enqueue(incident_id)
                await asyncio.sleep(3)
        except Exception:  # noqa: BLE001
            log.exception("worker loop error")
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
