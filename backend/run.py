"""Run one persistent MQTT consumer; SelectorEventLoop is required on Windows."""
import asyncio
import sys
import os

import uvicorn
from app.config import Settings


if __name__ == "__main__":
    # Disable URL access logs: OIDC callbacks carry short-lived authorization codes.
    settings = Settings()
    config = uvicorn.Config("app.main:app", host=settings.bind_host or ("0.0.0.0" if settings.environment == "production" else "127.0.0.1"), port=int(os.environ.get("PORT", "8000")), workers=1,
        ws_max_size=16384, access_log=False, limit_concurrency=200, timeout_keep_alive=10,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"))
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(uvicorn.Server(config).serve())
    else:
        asyncio.run(uvicorn.Server(config).serve())
