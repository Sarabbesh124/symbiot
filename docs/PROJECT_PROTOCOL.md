# Project integration contract, version 2

SYMBIOT is a shared project platform. The server does not assign GPIO pins or
invent a sensor, actuator, reading, or output. Existing ESP projects integrate
using this contract. The supplied Arduino adapter currently targets ESP32;
other ESP families need an implementation compatible with their networking and
TLS libraries. No claim is made that every board has been compiled or tested.

## Shared access over the internet

Secure device onboarding is currently blocked: the setup HTTP endpoint returns
503 without releasing credentials because no trusted device-delivery channel is
implemented. Registration and non-secret metadata remain available. The
checked-in firmware also lacks the claim and TLS flow described below.

The intended integration requires compatible firmware and a trusted delivery
channel before the board connects outward to a reachable HTTPS API and MQTT
broker. Other users sign in at the same public website URL. The owner grants
their account ID a `viewer` or `controller` role. A controller can read data and
send declared commands. Only the owner can manage credentials, delete the project
or grant access. Access can be removed without sharing an account password.

Users can be on different Wi-Fi networks. A private board address such as
`192.168.4.1` is only for local provisioning. It is not a remote-control address.

## Capability declaration

After claiming and on every broker connection, publish a JSON object containing
`device_id`, Unix timestamp `ts`, and `capabilities` to
`symbiot/DEVICE_ID/telemetry`, without retention. `capabilities` contains:

| Property | Meaning |
| --- | --- |
| `board` | Actual board or chip model; string, up to 80 characters |
| `firmware` | Project firmware version; string, up to 80 characters |
| `specifications` | Optional map of real hardware properties to boolean, numeric or string values; maximum 32 entries |
| `channels` | Map of project-defined channel IDs to the declarations below; maximum 64 entries |

Each channel declares `label`, `direction` (`input` or `output`), and `type`
(`boolean`, `integer`, `number`, `string`, or `enum`). Inputs report project data;
outputs accept remote commands and may also report their state. Optional fields
are `unit`, `minimum`, `maximum`, `options` (required nonempty unique strings for
enum), and `max_length` (default 256, up to 1024 for strings). IDs use letters,
digits, underscores or hyphens, with at most 64 characters. Definitions are
validated before storage. Numeric limits and enum options are enforced for
reported values and commands. Strings and enums have a length limit.

The manifest is sent on the device's already-authorized telemetry topic; no new
wildcard broker permission is introduced. The backend accepts packets up to
8192 bytes and timestamps no more than 300 seconds old or five seconds ahead.
Publish the declaration before readings. A new declaration replaces the prior
one and clears the previous displayed reading, avoiding mismatched old fields.

## Report only actual project data

Regular packets contain `device_id`, `ts`, and `data`, where `data` maps declared
channel IDs to values of their declared types. Empty `data: {}` is a heartbeat.
It does not generate or imply a sensor reading. Undeclared, wrongly typed,
out-of-range, retained or stale packets are rejected. Non-finite telemetry
numbers are rejected. A missing reading is shown as missing in the UI.

## Remote commands and acknowledgments

The authenticated controller sends `POST /api/devices/DEVICE_ID/commands` with
`target`, a typed scalar `state`, and a fresh UUID `request_id`. The historical
field name `state` now carries any declared scalar value, not just 0 or 1.
Arrays and arbitrary objects are not supported by this version.

The backend publishes `command_id`, `target`, `state`, and `expires_at` to the
device's exact command topic. Commands expire after 15 seconds, are never
retained, and require live device presence. The firmware validates again before
applying a command. The next telemetry packet may contain `ack` with matching
`command_id`, `target`, `state`, and `result`: `applied`, `expired`, `rejected`,
or `failed`. An acknowledgment confirms the firmware's report; physical feedback
must come from the project's own measurement. No physical success is invented.

The backend deduplicates request IDs. The Arduino adapter retains a bounded
16-command receipt journal. This is not an exactly-once guarantee across a
power cut between hardware action and journal persistence. Project adapters must
use idempotent operations or implement stronger recovery for their application.

## Integrate an existing Arduino project

Replace the empty hooks in `firmware/esp32/project.h` with the existing project's
functions. Do not flash the empty adapter over a working project and expect it
to discover its circuit.

| Hook | Responsibility |
| --- | --- |
| `setupProject` | Initialize the project's actual hardware |
| `loopProject` | Run its nonblocking application logic |
| `describeProject` | Declare real channels and their constraints |
| `readProject` | Fill values obtained from the actual project |
| `applyProjectCommand` | Validate and apply a declared command; return its actual result |
| `projectDisconnected` | Implement the project's own outage safety behavior |

The adapter reports actual ESP32 chip model, core count, flash size and SDK
version, but does not report external wiring automatically. The bundled build
profile is `esp32dev`; each other board needs its matching build profile and
physical validation. The latest adapter changes have not been hardware-tested.

## Sharing endpoints

- `GET /auth/session`: includes the signed-in user's account ID.
- `GET /api/devices`: owned and explicitly shared projects with access roles.
- `GET /api/devices/ID`: declared capabilities, latest data, recent history and commands.
- `POST /api/devices/ID/members`: owner grants `{user_id, role}` to an existing account.
- `GET /api/devices/ID/members`: owner lists project members.
- `DELETE /api/devices/ID/members/USER_ID`: owner removes access.
- `/ws`: delivers authorized live events; access is checked before delivery.

All browser writes require the existing session, allowed Origin and CSRF token.
Share account IDs rather than passwords. The setup HTTP endpoint does not
release device credentials; secure onboarding requires a trusted delivery
channel that has not yet been implemented.
