# Verification and handoff, 2026-12-27

## Verified in this change

- 42 backend tests pass using temporary SQLite databases and mocked external
  transports. The suite covers authentication/session/CSRF behavior, provisioning,
  credential recovery, project capabilities, typed commands and acknowledgments,
  access isolation, viewer/controller sharing, authorized live events, removal of
  shared access, packet validation, deduplication, expiry and reconnect behavior.
- Real temporary-database Alembic upgrades, repeat upgrades and preservation of
  legacy event rows pass. Revision is `0002_project_capabilities`. Migration also
  adds indexes for common device, command and event queries.
- Frontend lint, TypeScript and production static export pass.
- Fixed-pin runtime firmware behavior, raw ADC sample acquisition, relay-specific
  controls, illustrative charts and marketing placeholders were removed. The
  workspace renders only received capability declarations and reported values.
- The Arduino project adapter has empty default channels and hooks. It generates
  no readings or physical commands. Its chip specification fields query the ESP
  runtime, and projects provide their own actual channel implementation.
- Local database inspection found zero users, devices, events and commands.
  No persisted fake data needed deletion.
- Cloudflare CLI authentication check reports no signed-in account. No cloud
  publication or provider commissioning is claimed.

## Limits of verification

Tests do not establish real provider interoperability, PostgreSQL migration
behavior, internet connectivity, board compatibility or physical actuation.
The revised firmware has not been compiled or flashed. The prior firmware's
compile result does not apply to this version. Its exact-board build, project
hooks, resource limits, Wi-Fi/TLS behavior and outage policy require validation.

The generic wire contract is not an automatic circuit-discovery system. Existing
projects require firmware integration. The supplied Arduino target is ESP32;
other ESP families need compatible implementations and their own tests.

The frontend is a functional project workspace, not the final reference-based
visual design. No live authenticated browser journey against a real identity
provider is claimed. Backend sign-in, MQTT and CA settings remain unconfigured,
so local health can return 200 while readiness correctly returns 503.

## Deployment status

A temporary public HTTPS preview now forwards to the combined frontend/API on
this PC. Public page, asset and API health checks returned 200; unauthenticated
device access returned 401 and `.env` returned 404. See LOCAL_HTTPS_PREVIEW.md.
This is not a permanent cloud deployment. Identity and MQTT remain unconfigured;
readiness returns 503 and no real device operation is claimed. The permanent
Cloudflare Pages deployment script still requires a commissioned public backend.

See BACKEND_TRIAL_CHECKLIST.md for the two-person, cross-network acceptance trial
and PROJECT_PROTOCOL.md for project integration and supported field types.
