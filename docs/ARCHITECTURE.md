# Architecture and audit

## Current project model

The former fixed-input/fixed-relay assumptions have been removed. Devices publish
capability declarations and real typed readings; the backend validates declared
types and constraints. Owners can grant existing accounts viewer or controller
access. Shared listing, reads, command authorization and live event delivery use
those permissions. The database revision is `0002_project_capabilities`.
See PROJECT_PROTOCOL.md for the current wire and firmware integration contract.
The earlier sections below describe the original authentication/hosting design;
references to fixed relay commands are superseded by the typed contract.

## Verified starting state

The repository initially had a FastAPI subscriber, TLS MQTT validation, an event
table, owner-scoped in-memory WebSocket queues, environment-registered devices,
OIDC bearer validation, and a token-entry frontend. There was no signup flow,
browser session, migration history, device registration API, broker management
integration, setup portal, or command-ID correlation. Existing tests were local
software tests, not commissioning evidence. No cloud credentials were found.

## Concrete deployment

```text
ESP32 (Wi-Fi + validated TLS)
  ├─ HTTPS claim → api.example.com → Render persistent FastAPI container
  └─ MQTT 8883 → HiveMQ Cloud Starter → continuous aiomqtt subscriber
                                           │
Auth0 Universal Login ↔ Authlib backend      ├─ managed PostgreSQL
                                           └─ owner-scoped WSS → browser
Cloudflare Pages → app.example.com → static Next.js/React application
```

Cloudflare Pages serves a real `output: export` build. No Next.js server adapter
is needed for this frontend. The container's event loop remains alive between
requests, so MQTT consumption and cleanup jobs continue without browser traffic.
This process is intentionally not deployed as a request-scoped Vercel Function
or unchanged Python Worker. Managed PostgreSQL is required in production; SQLite
is only a development storage option, with no automatic cloud synchronization.

## Accounts

Authlib handles OIDC authorization code, PKCE S256, state and nonce. Auth0 owns
signup, password handling/recovery, verification, and MFA options. The backend
checks the ID token issuer and uses the `(issuer, subject)` pair as the unique
identity, not a claimed email or browser-supplied user ID. Users receive a random
opaque HttpOnly cookie. Only its SHA-256 digest is stored as the session lookup.
Provider tokens are Fernet-encrypted in PostgreSQL and refreshed server-side
under a per-session lock. Sessions have an absolute lifetime and are deleted on
logout. Temporary OAuth state uses a signed HttpOnly cookie; no long-lived access
or refresh token is placed in browser storage, URLs, or bundles. OAuth callback
authorization codes are short-lived protocol parameters; URL access logging is
disabled to keep them out of application logs.

Mutations require the authenticated session, an exact allowed Origin, and a CSRF
header from `/auth/session`. WSS requires an allowed Origin and the same cookie,
has at most four connections per account, and revalidates the session on a
15-second heartbeat/activity schedule. Provider SSO can remain signed in after
local application logout; local session replay no longer works.

## Registration and claiming

`POST /api/devices` creates a database-owned ID before broker calls. A provisioning
saga journals each created role/permission reference. A unique random board
password is never delivered until its effective role and exact permissions are
verified. Any broad default role is detached before setup is released. Names
are deterministic per device/version so cleanup can discover resources after
an ambiguous network response. Initial create checks management/read/search
capabilities; mutation privileges are verified through actual API operations.

The authenticated owner downloads setup exactly once with a CSRF-protected POST.
The response is not cacheable. The encrypted password copy is then erased from
the application database. A short-lived claim capability in the file is hashed
server-side. The Wi-Fi portal configures network access; the HTTPS claim consumes
account pairing separately. The same capability can retry a lost claim response
until first telemetry or expiry. It cannot transfer ownership. This is capability
claiming, not silicon identity attestation. After the first telemetry, the claim
hash is erased. Firmware preserves claimed state across normal restarts.

Revocation disables ingestion/control in PostgreSQL first, deletes the broker
credential, disconnects every known client using that username, detaches/removes
roles/permissions, and erases stored secret material. Broker failures remain
`cleanup_pending` and retry every 30 seconds. Deletion preserves a minimal
tombstone while removing telemetry, commands, and credential records after
cleanup. Rotation finishes old cleanup before issuing the next credential
version. Broker cache behavior and immediate disconnect guarantees still require
live cluster verification; application-level revocation is immediate.

## Telemetry and commands

Topics remain `symbiot/{device_id}/telemetry`, `/cmd`, and `/status`. Device ACLs
are exact, never `symbiot/+/…`. The backend wildcard subscriber is separate.
The registered/claimed owner, topic ID, and payload ID must agree. The backend
commits before broadcasting. Status and latest telemetry persist in PostgreSQL,
but active presence is reset after subscriber reconnect: retained online never
establishes liveness. Fresh telemetry is required before issuing a command.

Wire command:

```json
{"command_id":"00000000-0000-4000-8000-000000000001","target":"relay_1","state":1,"expires_at":1900000015}
```

Telemetry acknowledgment extension:

```json
{"device_id":"esp32_EXAMPLE","ts":1900000002,"data":{"v0":1234,"relay_1":1},"ack":{"command_id":"00000000-0000-4000-8000-000000000001","target":"relay_1","state":1,"result":"applied"}}
```

IDs/timestamps above are illustrative. Commands are generated with a UUID and a
15-second deadline; caller request IDs make HTTP duplicates idempotent. A reused
ID with different content/owner/device is rejected. A global mutation lock in the
single process serializes commands with credential lifecycle changes. States:
`queued`, `published`, `delivery_unknown`, `acknowledged`, and `expired`.
Broker PUBACK means `published`, not execution. Only a matching device, command
ID, target, state, and valid deadline acknowledges the command. Wrong/expired
reports do not confirm execution. Firmware rejects expired/far-future commands,
uses absolute-state operations, and keeps a 16-entry persistent receipt journal.
Duplicates do not re-actuate, including after reboot; boot deliberately sets the
relay off, so a historical receipt must not be interpreted as current state.

## Operations boundaries

One worker and one replica only. Presence, WebSocket fanout, refresh locks,
provisioning locks, and request rate limits are process-local. Before scale-out,
move these to shared coordination and publish events across replicas. Rolling
deploys can briefly run old/new processes concurrently; configure replacement
deployment/no-overlap or pause the old subscriber during rollout. A stable MQTT
client ID makes duplicate subscribers displace each other; it is not a scale-out
strategy.

Queues: 100 events per WebSocket, 1000 MQTT input messages, 20 device registrations
per account by default. Slow subscribers close with 1013 rather than silently
losing their view. HTTP limits are process-local and include connection limits,
rate buckets, and declared body-size checks. Apply a strict body/rate limit at
the ingress too; IP-based limiting requires trustworthy proxy configuration.
Use provider monitoring, database backups, retention, certificate/key rotation,
and broker/identity audit logs. Encryption keys must be backed up privately:
changing the Fernet key without re-encrypting stored rows invalidates sessions
and any unissued setup secrets.
