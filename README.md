# SYMBIOT

A shared workspace for ESP projects, with server-managed accounts, registration,
project-defined capabilities, typed data and commands, and explicit viewer or
controller access for other users. No sensor, output, pin or reading is assumed.
The previous illustrative marketing UI has been replaced by a functional project
workspace. The final visual design awaits the user's reference.

See [the integration contract](docs/PROJECT_PROTOCOL.md) and
[the two-person trial checklist](docs/BACKEND_TRIAL_CHECKLIST.md). The current
Arduino adapter targets ESP32 and exposes project hooks; other ESP families
need compatible adapters and board-specific verification. This is not a claim
that every unmodified ESP project can connect automatically.

The [scheduling API and external solver contract](docs/SCHEDULING_API.md)
describe advisory appliance planning, forecasts, and projected alerts. Plans do
not operate devices or represent measured telemetry.

**Implementation is not a completed cloud deployment.** No provider accounts,
cluster, production database, custom domains, or hardware have been configured.
See [verification](docs/VERIFICATION.md), [deployment](docs/DEPLOYMENT.md), [architecture](docs/ARCHITECTURE.md), and
[the beginner checklist](docs/USER_GUIDE.md). The verification report records the
actual checks separately from commissioning requirements.

## What's changed

- Auth0/OIDC authorization-code login/signup via Authlib, PKCE/nonce/state checks,
  opaque HttpOnly session cookies, server-side encrypted tokens and refresh.
  The normal UI contains no manual API token form.
- PostgreSQL production schema with an Alembic migration: users, sessions,
  devices/ownership, broker credential references and cleanup journal, events,
  persistent device status, and commands/acknowledgments.
- Add Device, rename, detail/history, controls,
  revocation, credential rotation, deletion, and owner-managed sharing.
- Secure onboarding is blocked: the setup HTTP endpoint returns 503 without
  releasing or consuming credentials until a trusted device-delivery channel
  exists. Registration and non-secret device metadata remain available.
- HiveMQ Starter/Enterprise management adapter using documented credential,
  role, permission, and client-session APIs. Exact per-device ACLs, no shared
  board credentials. Partial operations are journaled and cleaned up on retry.
- The checked-in ESP32 sketch uses static settings and plaintext MQTT, publishes
  retained status/LWT, and implements bounded command-ID deduplication. Its
  default project hooks report Wi-Fi signal and uptime only. It does not
  implement the normal claim or TLS flow and is for local open testing only.
- Commands have UUIDs and a 15-second expiry. QoS 1 broker receipt, correlated
  device acknowledgment, and physical actuator feedback are distinct. Command
  values can be booleans, numbers, strings or enums declared by the project.
- Static Next.js export for Cloudflare Pages; persistent Python container for
  MQTT/API/WSS; managed PostgreSQL. Exactly one API worker/replica for now.

## Local startup (operator)

From `backend/` on Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock.txt
.\.venv\Scripts\python.exe scripts/init_local.py
# Enter provider settings in backend/.env privately. Do not paste secrets in chat.
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe run.py
```

On macOS/Linux replace `.\.venv\Scripts\python.exe` with `.venv/bin/python`.
Python 3.14 is the resolved/tested backend baseline. Run commands from `backend/`
so `.env`, migrations, and local database paths resolve correctly. `init_local.py`
refuses to overwrite an existing `.env`. It generates keys without printing them.
Provider settings are entered once by the operator, never by end users.

Without Auth0/HiveMQ configuration the local service provides health and a
sign-in-unavailable UI. It does not pretend to authenticate or connect devices.
Do not add fake production credentials to bypass that state.

### Test the checked-in ESP32 sketch locally

The current firmware and normal authenticated provisioning are incompatible:
the sketch cannot claim its generated ID or use TLS. For local development only,
set the following in the backend process environment or private `.env`:

```dotenv
SYMBIOT_ENVIRONMENT=development
SYMBIOT_OPEN_TEST_MODE=true
SYMBIOT_BIND_HOST=127.0.0.1
SYMBIOT_MQTT_HOST=broker.hivemq.com
SYMBIOT_MQTT_PORT=1883
SYMBIOT_MQTT_USE_TLS=false
SYMBIOT_MQTT_TOPIC_PREFIX=symbiot-f9f77a03
```

Leave MQTT username and password empty for this plaintext test. Open test mode
has no sign-in and the public broker has no device authentication: anyone with
access to its topics can publish or subscribe. Do not expose the local API via a
proxy or tunnel and do not use real loads or sensitive data in this mode. The
prefix above matches the checked-in sketch; use a unique matching prefix when
configuring both sides. Start the backend before the board. If the backend starts
after an already-connected board and has no stored capability declaration,
reconnect or restart the board after the backend has connected to MQTT. The
sketch republishes its non-retained manifest on reconnect; until then, periodic
readings without a stored declaration are rejected, and an unknown device may
not appear. No channels are inferred from readings.

For normal operation, use TLS-capable firmware implementing the claim protocol
and configure the backend's private identity, broker, and provisioning settings.
Secure onboarding additionally requires a trusted device-delivery channel; the
setup HTTP endpoint is disabled until one exists. Neither this test
configuration nor the checked-in sketch establishes that path.

From `frontend/`:

```powershell
npm.cmd ci
# Copy .env.example to .env.local; the only setting is the public API origin.
npm.cmd run dev
```

Open http://localhost:3000. For a production static preview:

```powershell
npm.cmd run build
npm.cmd start
```

`out/` is the Cloudflare Pages publish directory. `npm start` serves that output;
`next start` cannot serve a static export. The preview server is for local use.

## Checks

```powershell
# backend/
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip check
# frontend/
npm.cmd run lint
npx.cmd --no-install tsc --noEmit
npm.cmd run build
```

Tests use temporary SQLite databases and mocked provider/MQTT calls. Migration
tests execute Alembic against actual temporary database files. This does not
prove PostgreSQL or cloud-service interoperability. The operator can run
`python -m scripts.cloud_check` **after** real service configuration for a
read-only cloud preflight.

Firmware uses its own environment because PlatformIO's web-server dependencies
conflict with the API's versions:

```powershell
# firmware/
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install platformio==6.1.18
.\.venv\Scripts\python.exe -m platformio run
```

`firmware/platformio.ini` pins platform and library versions. To flash/monitor,
follow [the user guide](docs/USER_GUIDE.md); flashing is a separate hardware action.

## Honest limits

There is no durable board-side telemetry queue or exactly-once delivery. MQTT
telemetry/ack reports use PubSubClient QoS 0, so outages may lose readings and
acknowledgments. Server queues are bounded. Commands expire and are not retained
or automatically replayed after an uncertain delivery. Mechanical relay state
requires independent sensing; an acknowledgment alone does not measure it.

The deployment guide requires same-site custom frontend/API domains for reliable
Secure SameSite=Lax cookies. Cross-site `pages.dev` + `onrender.com` cookies are
not the recommended production setup. Multiple replicas remain disabled until
shared presence, locking, rate limiting, and pub/sub fanout are implemented.
