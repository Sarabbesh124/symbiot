"""Operator-only read-only cloud preflight. Never prints settings or secrets."""
import asyncio
import ssl
import aiomqtt
from app.config import Settings
from app.broker_admin import HiveMQAdmin
from app.platform_store import PlatformStore


async def main():
    settings = Settings()
    admin = HiveMQAdmin(settings)
    store = PlatformStore(settings.database_url)
    try:
        await store.start()
        await store.ready()
        print("Database migration/read check: passed")
        await admin.request("GET", "/mqtt/roles")
        await admin.request("GET", "/mqtt/permissions")
        # Search support is required for disconnecting all sessions of a revoked username.
        await admin.request("GET", "/a/mqtt/clients/search", params={"string-filter": "USER_NAME:EQ:symbiot-preflight-no-such-user", "limit": 50})
        print("Broker management API/read/search capabilities: passed")
        tls = ssl.create_default_context(cafile=settings.mqtt_ca_file)
        async with aiomqtt.Client(settings.mqtt_host, port=8883, username=settings.mqtt_username,
            password=settings.mqtt_password.get_secret_value(), tls_context=tls, identifier="symbiot-preflight", clean_session=True) as client:
            for topic in (f"{settings.mqtt_topic_prefix}/+/telemetry", f"{settings.mqtt_topic_prefix}/+/status"):
                codes = await client.subscribe(topic, qos=1)
                if any(getattr(code, "is_failure", False) or int(getattr(code, "value", code)) >= 128 for code in codes):
                    raise RuntimeError("Subscription denied")
            print("Broker TLS, backend authentication, and subscriptions: passed")
    except Exception:
        print("Cloud preflight failed. Check provider setup, privileges, certificates, and operator environment. No secret values were printed.")
        raise SystemExit(1) from None
    finally:
        await admin.close(); await store.close()


if __name__ == "__main__":
    import sys
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner: runner.run(main())
    else: asyncio.run(main())
