"""Background worker foundation. Queue processing is intentionally disabled until
campaign delivery rules and authorized Telegram targets are configured."""
import asyncio
import logging
import os

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bat-helper-worker")

async def main():
    if not os.getenv("DATABASE_URL"):
        log.error("DATABASE_URL is missing; worker cannot start")
        raise SystemExit(1)
    log.info("Worker started. No outbound jobs are enabled in this foundation build.")
    while True:
        await asyncio.sleep(30)

if __name__ == "__main__":
    asyncio.run(main())
