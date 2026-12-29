# Shared ESP project trial

This replaces the former checklist that assumed one sensor and one relay.
Implementation is not physical verification. See PROJECT_PROTOCOL.md for the
project integration contract and supported value types.

## Source coverage

| Requirement | Source status | Real-world status |
| --- | --- | --- |
| Project-defined inputs and outputs | Capability declaration, typed readings and commands | Pending physical trial |
| No fabricated channels or readings | Empty default adapter; no demo charts or generated values in app | Confirm no values appear before the project reports them |
| Actual hardware specifications | ESP32 adapter reports chip, cores, flash and SDK | Pending compilation and physical validation of revised adapter |
| Both people manage the same board | Owner/controller roles, shared listing, command API, live events | Pending two-account internet trial |
| View-only sharing and revocation | Viewer role; owner-only membership/credentials/deletion | Pending real-account trial |
| Any existing project | Transport contract and integration hooks | Each project needs an adapter; universal board compatibility is not verified |
| Worldwide website | Static Cloudflare build target | Deployment and public backend configuration pending |

## Preparation

- [ ] Configure real sign-in, MQTT broker administration and CA roots privately.
- [ ] Configure a board-reachable HTTPS backend and persistent database.
- [ ] Run `alembic upgrade head` and start the API. Check `/health` and `/ready`; health alone is insufficient.
- [ ] Both users can sign in at the same public website URL.
- [ ] Select the actual board's build profile. Integrate its project using `project.h` or implement the protocol in its existing firmware.
- [ ] Compile the revised firmware for this exact board; verify pin setup and outage behavior belong to the actual project.
- [ ] **Blocked:** verify secure setup delivery, device claim, and broker connection after a trusted device-delivery channel and compatible firmware are implemented.

## Cross-network acceptance

- [ ] Owner and friend use different internet connections and the same public site URL.
- [ ] Device's real board/firmware information appears after its capability declaration.
- [ ] Only the project's declared channels appear. No fixed sensor or output is assumed.
- [ ] Field labels, types, units, numeric limits and enum options match the project.
- [ ] Before data arrives, UI reports missing data. Empty heartbeats create no measurements.
- [ ] Real project changes produce the correct typed readings and timestamps.
- [ ] Undeclared, wrongly typed, out-of-range and stale readings are rejected.
- [ ] Friend supplies their account ID; owner grants viewer access.
- [ ] Viewer sees the shared project but cannot send commands or manage credentials/members.
- [ ] Owner changes access to controller; friend can send a valid declared command.
- [ ] Both users see the command and its actual acknowledgment status.
- [ ] Board operator independently confirms physical effect where applicable.
- [ ] Wrong output names, types and ranges are rejected without hardware changes.
- [ ] Repeated request ID does not create a second command; conflicting reuse is rejected.
- [ ] Owner removes access; friend loses listing, reads, control and live data access.
- [ ] Unrelated third account cannot discover or operate the project.
- [ ] Network outage, reboot and reconnect follow the project's intended safety policy.
- [ ] Expired commands do not run after reconnection.
- [ ] Real readings persist after API restart.
- [ ] Credential revocation and rotation work against the actual broker.
- [ ] Deleting a disposable project removes history, membership and broker resources.

## Record results

- Board and project:
- Firmware/build profile:
- Public website and API URLs:
- Date and testers:
- Passed items and evidence:
- Failed/blocked items:
- Backend accepted by user:
- Frontend reference and final design: pending user reference.

Do not record credentials, cookies, setup files or Wi-Fi passwords in evidence.
