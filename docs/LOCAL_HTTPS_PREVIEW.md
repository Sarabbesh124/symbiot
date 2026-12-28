# Local HTTPS testing preview

The frontend and API can run together on this PC, behind an official Cloudflare
Quick Tunnel. This is a temporary testing link, not a permanent cloud deployment.
The PC, backend process and tunnel process must remain running. A restarted
Quick Tunnel receives a different hostname.

The current address and process IDs are recorded in the ignored file
`../.local-tools/preview.json` relative to the project folder. This file contains
public routing metadata, not credentials. The tunnel executable and logs also
live in that ignored directory. Do not share private backend configuration.

## Local configuration

The running preview uses process environment settings, preserving backend/.env:

- `SYMBIOT_HTTPS_ONLY=true`: Secure OAuth and account cookies with local storage.
- `SYMBIOT_SERVE_FRONTEND=true`: serve the built frontend after all API routes.
- `SYMBIOT_BIND_HOST=127.0.0.1`: keep the application listener on loopback.
- `SYMBIOT_FRONTEND_URL` and `SYMBIOT_PUBLIC_API_URL`: the same public HTTPS origin.
- `SYMBIOT_ALLOWED_ORIGINS`: an explicit list including that public origin.

Build the frontend without a NEXT_PUBLIC_API_URL override for same-origin API
requests. WebSockets resolve relative to the page origin too. The local combined
site is `http://localhost:8000`; authenticated use should use the public HTTPS
address so its Secure cookies and callbacks use the same origin.

The static server serves only `frontend/out`. Private API routes retain their
session checks, and backend configuration/database files are not static assets.
The preview applies no-store, no-sniff, frame-denial and permissions headers.

## Current scope

Public page, JavaScript assets and API health were checked successfully. A private
device request without a session returns 401; `.env` returns 404. Backend tests
pass including combined frontend/API hosting and HTTPS-preview settings.

Sign-in and MQTT services are not configured, so device registration and remote
control are not ready. `/ready` therefore returns 503, even though `/health`
returns 200. No demo credentials or simulated devices are introduced.

The HTTPS tunnel does not provide an MQTT TLS broker. An actual ESP32 still needs
compatible firmware, owner registration, its private setup and claim, valid API
and broker CA roots, and a reachable MQTT service. No board was flashed or reset.

## Runtime files and cleanup

Build-time Node dependencies, npm caches and Next build intermediates can be
removed after export. Keep `frontend/out`, `backend/.venv`, and the running
`.local-tools/cloudflared.exe` for this preview. These runtime files will increase
the folder size compared with source-only storage.

Stopping the recorded API/tunnel processes stops public availability. Match each
recorded process to its executable before stopping it; process IDs can be reused.
No Windows startup service or firewall port-forwarding rule was installed.
