# Operator deployment guide — not deployed yet

For the active temporary HTTPS preview served from this PC, see
[LOCAL_HTTPS_PREVIEW.md](LOCAL_HTTPS_PREVIEW.md). The permanent cloud deployment
below remains uncommissioned; the preview does not configure identity or MQTT.

## Current Cloudflare handoff

The frontend now renders project-defined channels and owner-managed sharing.
The CLI authentication check on 2026-12-27 reported no signed-in Cloudflare
account. No public deployment is claimed. The local backend also has no identity
or MQTT provider configured, so readiness returns 503.

After sign-in and commissioning a real HTTPS backend, from `frontend/`:

```powershell
$env:NEXT_PUBLIC_API_URL = 'https://api.YOUR-DOMAIN'
$env:CLOUDFLARE_PROJECT_NAME = 'YOUR-PAGES-PROJECT'
npm.cmd run deploy:cloudflare
```

Replace the placeholders with actual origins and project names. The deployment
script checks backend readiness, builds the static site, then uploads `out/`
through Wrangler. It refuses to publish a localhost API configuration. Use
same-site custom frontend/API domains for the current session architecture.
The Python/MQTT process requires its own persistent runtime; uploading the
frontend alone does not deploy the API or integrate a physical project.

The user selected preparation for Auth0, HiveMQ Cloud Starter, Cloudflare Pages,
Render, and managed PostgreSQL. No account exists in this session, no service has
been purchased, and no deployment is claimed. The following is one-time operator
work. End users only sign in and add a device.

## 1. Prepare the repository and domains

Use `symbiot/` as the Git repository root for the supplied `render.yaml` paths.
If you instead commit the enclosing directory, change Render's root directory
to `symbiot/backend` and Cloudflare's root to `symbiot/frontend`. No Git remote
has been created or pushed automatically.

Use same-site custom domains, for example `app.example.com` (Cloudflare Pages)
and `api.example.com` (Render). Both must use HTTPS. This is required for the
chosen Secure SameSite=Lax cross-origin cookie architecture. The unrelated
default `pages.dev` and `onrender.com` hosts are not a reliable substitute; browsers
block third-party cookies. Local development uses `localhost` consistently on
ports 3000 and 8000. Do not mix localhost with 127.0.0.1 for auth testing.

## 2. Configure Auth0 once

Create a tenant and a **Regular Web Application**. Enable Universal Login and a
database connection with signup. Configure verification/password recovery in
Auth0; enable MFA according to your deployment needs.

Allowed callback URL: `https://api.example.com/auth/callback`.
For development also allow `http://localhost:8000/auth/callback`.
Allowed application origin: `https://app.example.com` (and localhost:3000 for dev).
Enable the refresh-token grant and rotation. The app requests `offline_access`;
if using a custom API audience, enable offline access for that API too.
Use the application's **POST** token-endpoint authentication method; the backend
uses `client_secret_post` over TLS for both code exchange and refresh.

Enter these **server-side** in Render Environment or local `backend/.env`:

```dotenv
SYMBIOT_OIDC_ISSUER=https://YOUR-TENANT.auth0.com/
SYMBIOT_OIDC_METADATA_URL=https://YOUR-TENANT.auth0.com/.well-known/openid-configuration
SYMBIOT_OIDC_CLIENT_ID=YOUR-PUBLIC-CLIENT-ID
SYMBIOT_OIDC_CLIENT_SECRET=ENTER-PRIVATELY-IN-PROVIDER-ENVIRONMENT
```

The issuer's trailing slash must match exactly. `SYMBIOT_OIDC_AUDIENCE` is optional
unless you configure an Auth0 API identifier. Never copy the secret into a
`NEXT_PUBLIC_` setting, source control, screenshots, or chat. The frontend's Sign
up button uses Auth0's supported `screen_hint=signup`. Token refresh is on the
server; users never paste tokens. Actual Auth0 interoperability remains to be
verified after tenant configuration.

## 3. Provision HiveMQ Cloud Starter

**Plan limitation:** HiveMQ Serverless does not expose the management REST API
needed for automated roles/credential provisioning. This implementation supports
Starter or Enterprise, not a workaround using shared credentials. Review current
prices/terms yourself before creating paid services. No purchase is authorized
or executed by this guide.

Record the bare TLS broker hostname and port 8883. Use the cluster's documented
management API origin, organization ID, and cluster ID. Do not guess that the
broker hostname is also the REST API hostname. The adapter uses the public
`/api/v2/orgs/{orgId}/clusters/{clusterId}` contract. It requires client search
(`a/mqtt/clients/search`, documented for broker 4.42.0+) to revoke all sessions
using a credential. Upgrade/obtain the required capability before commissioning
if the cluster does not support it; the app fails closed on preflight failure.

Create an operator API token with credentials, roles, permissions, role/user
assignment, client search/disconnect, and the required Cluster Read/Write
privileges. Store it only in `SYMBIOT_HIVEMQ_API_TOKEN`. Set plan, API origin,
organization, and cluster IDs in the matching `SYMBIOT_HIVEMQ_*` settings.

Create a separate **backend MQTT identity** once with:

| Action | Topic | QoS | Retained publish |
| --- | --- | --- | --- |
| Subscribe | `symbiot/+/telemetry` | 0, 1 | n/a |
| Subscribe | `symbiot/+/status` | 0, 1 | n/a |
| Publish | `symbiot/+/cmd` | 1 | **No** |

Deny all other operations and remove broad default roles. Store this username
and password in `SYMBIOT_MQTT_USERNAME/PASSWORD`. Each Add Device creates a new
random board password and its own exact permissions:

| Board action | Exact topic | Retained |
| --- | --- | --- |
| Publish telemetry | `symbiot/DEVICE_ID/telemetry` | no |
| Publish online/LWT | `symbiot/DEVICE_ID/status` | yes |
| Subscribe commands | `symbiot/DEVICE_ID/cmd` | no retained command publishing |

Ensure unused credentials without a role have no default global permissions.
The adapter detaches unexpected roles and verifies the resulting role/permission
set before releasing setup. Clear any historical retained commands using an
administrator identity before enabling actuators. PubSubClient cannot expose
the incoming retained flag, so non-retained command ACLs are mandatory.

Verify actual denies: a board cannot publish another ID, subscribe another board,
publish commands, or access broad wildcards. Verify revoked credentials cannot
reconnect after cache propagation and that all already-connected sessions are
disconnected. The app immediately rejects revoked-device data regardless of
broker availability, but cloud cache/disconnect semantics need real tests.

## 4. Managed PostgreSQL and secrets

Create a managed PostgreSQL database in the backend's region (Render Postgres is
the concrete default; another verified-TLS PostgreSQL service is compatible).
The database must exist before migrations. Set its encoded connection URI to:

```dotenv
SYMBIOT_STORAGE_MODE=cloud
SYMBIOT_CLOUD_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@CERTIFICATE-HOST/DB?sslmode=verify-full&sslrootcert=system
```

Use the provider's certificate hostname, not a private IP with no matching
certificate. URL-encode special characters. If the provider uses a private CA,
use its actual CA file for `sslrootcert`. Confirm the exact TLS and root-store
requirements with the provider. The app refuses insecure `sslmode=require` and
never falls back to SQLite in production. Restrict database network access to
the backend where supported, configure backups/PITR and retention, and test a
restore before relying on it. No real PostgreSQL connection was available here.

Generate the application keys locally with `scripts/init_local.py`. Transfer the
generated session secret and Fernet key privately to Render environment settings;
never paste them into chat. Back up the encryption key separately from the DB.
`SYMBIOT_ENVIRONMENT=production` enforces PostgreSQL, HTTPS, and required keys.

Obtain the **actual issuing root CA PEM** for the HiveMQ hostname and the API's
HTTPS certificate from their providers' trusted documentation. Upload small CA
bundles as Render secret files `broker-root.pem` and `api-root.pem`. Set their
paths to `/etc/secrets/broker-root.pem` and `/etc/secrets/api-root.pem`. These
certificates are public trust anchors, not private keys. Keep server private keys
out of the app: Render terminates HTTPS. Validate the chain/hostname and plan
certificate rotation before firmware commissioning. Never disable verification.

## 5. Deploy the persistent backend

The supplied `render.yaml` is a template for a **paid, non-sleeping** Docker web
service with one instance. Review current service plans and billing before
applying it. A free sleeping service does not meet the continuous subscriber
goal. Create/configure managed PostgreSQL separately and provide its URI.

Set every required `sync: false` secret/value in Render. Set the public API URL,
frontend URL, exact JSON allowed-origins list, Auth0, broker, and database fields.
The Docker image installs pinned `requirements.lock.txt`, runs unprivileged,
binds `$PORT`, disables URL access logs, and limits concurrent connections.
The pre-deploy command `python -m alembic upgrade head` applies migrations before
startup. Startup refuses a missing/wrong schema revision. The baseline preserves
an existing legacy `events` table; it does not guess ownership for old environment
devices. Re-register them through the new flow.

Render provides HTTPS/WSS termination. Keep the service behind its ingress; do
not expose the container's raw port publicly. Configure request body limits and
rate controls at ingress. The application caps declared bodies at 32 KiB and
streamed bodies are also bounded. Do not trust arbitrary forwarded client-IP
headers. Set `FORWARDED_ALLOW_IPS` only to the verified proxy addresses/network,
or retain the safe default. Rate limits are supplementary, not a substitute for
provider-level abuse protection.

`/health` is cheap liveness; `/ready` additionally verifies the subscriber,
database, account setup, and management API read/search capabilities. Use
`/health` for deploy checks to avoid restart loops during temporary broker
outages. Monitor `/ready` separately. Use replacement deployments with no
overlapping old/new consumer; do not enable horizontal autoscaling yet.

## 6. Cloudflare Pages frontend

Import the Git repository into Pages. Root directory `frontend`, build command
`npm ci && npm run build`, output directory `out`. Use a Node version compatible
with the installed Next.js version (local checks used Node 26). Configure the
public build-time `NEXT_PUBLIC_API_URL=https://api.example.com`. It contains no
secret. Add `app.example.com` as the Pages custom domain and enable HTTPS.

The frontend is a static export; no adapter or Python process runs on Pages.
WSS and API calls go to the persistent backend using cookies. Rebuild when the
API origin changes. `_headers` adds browser security headers. The local preview
script is not a production hosting server.

## 7. Commissioning and monitoring

From an operator-configured backend environment run `python -m scripts.cloud_check`.
It checks DB migration/read access, management read/search APIs, and backend MQTT
TLS/auth/subscriptions without changing the broker. It does not prove mutation
privileges or device ACL denies. Then use a disposable device registration to
verify create, role isolation, setup download, claim, rotate, revoke, delete,
and interruption cleanup on the actual cluster.

Create two real users and prove all device/history/command/setup APIs and WSS
are isolated. Exercise access-token expiry/refresh, session expiry, logout, and
Auth0 error/denial flows. Verify SameSite/Secure/HttpOnly cookies in production.
Confirm PostgreSQL persists across container replacement.

Finally flash a physical ESP32 and follow [USER_GUIDE.md](USER_GUIDE.md). Verify
relay acknowledgment with the same command ID, actual GPIO/electrical behavior,
duplicates, expired messages, power loss, 30-second internet loss, LWT timing,
reconnect, and setup reset. Cold boot is off. Offline fail-safe is 30 seconds
**after MQTT loss is detected**, plus keepalive/socket detection latency. A
graceful MQTT disconnect does not fire LWT. Enable provider uptime/error alerts,
secret/token rotation reminders, broker queue metrics, database retention jobs,
and tested backup restoration. Do not label the platform complete until these
cloud and hardware acceptance checks pass.

References checked during implementation:

- [HiveMQ Starter automation](https://www.hivemq.com/blog/programmatic-workflows-via-rest-api-support-hivemq-cloud-starter/)
- [HiveMQ REST API and public specification](https://docs.hivemq.com/hivemq-cloud/rest-api.html)
- [HiveMQ plan comparison](https://www.hivemq.com/blog/hivemq-cloud-serverless-vs-starter-mqtt-iot-or-iiot/)
- [Authlib Starlette OAuth](https://docs.authlib.org/en/latest/client/starlette.html)
- [Cloudflare static Next.js deployment](https://developers.cloudflare.com/pages/framework-guides/nextjs/deploy-a-static-nextjs-site/)
- [Render Blueprint reference](https://render.com/docs/blueprint-spec)
