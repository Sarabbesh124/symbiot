"""HiveMQ Cloud Starter/Enterprise API adapter; no wildcard device grants.

Contract: https://docs.hivemq.com/hivemq-cloud/rest-api/specification/public-saas-openapi.yml
"""
from urllib.parse import quote, parse_qs, urlsplit

import httpx
import time


class BrokerError(Exception):
    pass


class HiveMQAdmin:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.http = httpx.AsyncClient(base_url=settings.hivemq_api_url or "https://unconfigured.invalid", timeout=15,
            headers={"Authorization": f"Bearer {settings.hivemq_api_token.get_secret_value()}"}, transport=transport, follow_redirects=False)
        self.prefix = f"/api/v2/orgs/{quote(settings.hivemq_org_id, safe='')}/clusters/{quote(settings.hivemq_cluster_id, safe='')}"
        self.checked_at = -1000

    @property
    def configured(self):
        return bool(self.settings.hivemq_plan in {"starter", "enterprise"} and self.settings.hivemq_api_url and self.settings.hivemq_api_token.get_secret_value() and self.settings.hivemq_org_id and self.settings.hivemq_cluster_id)

    async def request(self, method, path, **kwargs):
        if not self.configured:
            raise BrokerError("HiveMQ management is not configured")
        try:
            response = await self.http.request(method, self.prefix + path, **kwargs)
            if method == "DELETE" and response.status_code == 404:
                return {}
            response.raise_for_status()
            return response.json() if response.content else {}
        except (httpx.HTTPError, ValueError):
            # Do not return provider bodies, URLs, headers, or credentials to users/logs.
            raise BrokerError("HiveMQ management request failed") from None

    async def provision(self, device_id, username, password, refs, journal):
        role_name = username
        # Names are deterministic so an interrupted/ambiguous POST can be reconciled.
        refs.setdefault("role_name", role_name)
        refs.setdefault("permission_names", [f"{username}_{kind}" for kind in ("telemetry", "cmd", "status")])
        refs.setdefault("permissions", [])
        await journal(refs)
        role = await self.request("POST", "/mqtt/roles", json={"role": {"name": role_name, "description": "SYMBIOT isolated device"}})
        refs["role"] = str(role["roleInfo"]["id"])
        await journal(refs)
        for kind, name in zip(("telemetry", "cmd", "status"), refs["permission_names"]):
            permission = {"name": name, "description": "SYMBIOT exact device topic", "topic": f"{self.settings.mqtt_topic_prefix}/{device_id}/{kind}",
                "publishAllowed": kind != "cmd", "subscribeAllowed": kind == "cmd", "qos0Allowed": kind != "cmd", "qos1Allowed": True,
                "qos2Allowed": False, "retainedMsgsAllowed": kind == "status", "sharedSubAllowed": False, "sharedGroup": ""}
            result = await self.request("POST", "/mqtt/permissions", json={"permission": permission})
            permission_id = str(result["permissionInfo"]["id"])
            refs["permissions"].append(permission_id)
            await journal(refs)
            await self.request("PUT", f"/mqtt/roles/{refs['role']}/permissions/{permission_id}/attach")
        # No secret is exposed until the user's effective role set is verified.
        await self.request("POST", "/mqtt/credentials", json={"username": username, "password": password})
        refs["credential"] = username
        await journal(refs)
        assigned = await self.request("GET", f"/user/{quote(username, safe='')}/roles")
        for role in assigned.get("roleRefs", []):
            if str(role["roleId"]) != refs["role"]:
                await self.request("PUT", f"/user/{quote(username, safe='')}/roles/{role['roleId']}/detach")
        await self.request("PUT", f"/user/{quote(username, safe='')}/roles/{refs['role']}/attach")
        verified = await self.request("GET", f"/user/{quote(username, safe='')}/roles")
        if {str(role["roleId"]) for role in verified.get("roleRefs", [])} != {refs["role"]}:
            raise BrokerError("Isolated broker role verification failed")
        granted = await self.request("GET", f"/mqtt/roles/{refs['role']}/permissions")
        actual = {str(item["permissionInfo"]["id"]) for item in granted.get("permissions", [])}
        if actual != set(refs["permissions"]):
            raise BrokerError("Isolated broker permissions verification failed")
        return refs

    async def preflight(self):
        if time.monotonic() - self.checked_at < 60:
            return
        roles = await self.request("GET", "/mqtt/roles")
        permissions = await self.request("GET", "/mqtt/permissions")
        search = await self.request("GET", "/a/mqtt/clients/search", params={"string-filter": "USER_NAME:EQ:symbiot-preflight-no-such-user", "limit": 50})
        if not isinstance(roles.get("roles"), list) or not isinstance(permissions.get("permissions"), list) or not isinstance(search.get("items"), list):
            raise BrokerError("Broker management capabilities are incompatible")
        self.checked_at = time.monotonic()

    async def cleanup(self, device_id, username, refs):
        # Delete credentials first, then disconnect all sessions using that username.
        await self.request("DELETE", f"/mqtt/credentials/username/{quote(username, safe='')}")
        cursor = None
        for _ in range(100):
            params = {"string-filter": f"USER_NAME:EQ:{username}", "limit": 500}
            if cursor:
                params["cursor"] = cursor
            page = await self.request("GET", "/a/mqtt/clients/search", params=params)
            for client in page.get("items", []):
                await self.request("DELETE", f"/mqtt/clients/{quote(client['id'], safe='')}/connection")
            next_link = page.get("_links", {}).get("next")
            if not next_link:
                break
            if isinstance(next_link, dict):
                next_link = next_link.get("href", "")
            cursor = parse_qs(urlsplit(next_link).query).get("cursor", [None])[0]
            if not cursor:
                raise BrokerError("Unsupported broker pagination")
        else:
            raise BrokerError("Broker cleanup exceeds pagination limit")
        # Reconcile resources whose creation response was lost before journaling.
        roles = await self.request("GET", "/mqtt/roles")
        role_ids = {str(item["roleInfo"]["id"]) for item in roles.get("roles", []) if item["roleInfo"]["name"] == username}
        if refs.get("role"):
            role_ids.add(str(refs["role"]))
        permissions = await self.request("GET", "/mqtt/permissions")
        permission_ids = set(map(str, refs.get("permissions", [])))
        names = {f"{username}_{kind}" for kind in ("telemetry", "cmd", "status")}
        for item in permissions.get("permissions", []):
            if item["permissionInfo"]["name"] in names:
                permission_ids.add(str(item["permissionInfo"]["id"]))
        for role in role_ids:
            for permission in permission_ids:
                # Detach is idempotent in the documented API only for existing links.
                try:
                    await self.request("PUT", f"/mqtt/roles/{role}/permissions/{permission}/detach")
                except BrokerError:
                    pass
            await self.request("DELETE", f"/mqtt/roles/{role}")
        for permission in permission_ids:
            await self.request("DELETE", f"/mqtt/permissions/{permission}")

    async def close(self):
        await self.http.aclose()
