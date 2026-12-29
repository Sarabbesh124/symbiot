# Connect and share an existing ESP project

**Secure onboarding is currently unavailable.** The setup HTTP endpoint does not
release credentials, and no trusted delivery channel or compatible claim/TLS
firmware is implemented. The steps below describe preparation and sharing; they
do not establish a working secure device connection.

1. The platform operator configures the public website, HTTPS API, identity
   service and MQTT broker. Both people use the same public website URL from
   their own internet connections. Localhost and a board's private setup IP are
   not shared internet addresses.
2. Integrate the project's firmware with the protocol in PROJECT_PROTOCOL.md.
   On ESP32 Arduino, `firmware/esp32/project.h` exposes hooks for real channel
   declarations, actual readings and command handling. The default hooks report
   Wi-Fi signal and uptime; they do not declare appliance sensors or controls.
3. The owner can sign in and register a project with its actual board model.
   Device setup remains blocked until a trusted delivery channel and compatible
   firmware have been implemented and verified.
4. Friend signs in at the same website and sends the owner their account ID.
   Owner opens the project, grants view-only or controller access, and can
   remove that access later. Account passwords are never shared.
5. Both users can view the shared project; controllers can send declared output
   values. Verify command acknowledgment and the actual effect on hardware.
6. Revoke the board when access should end.

The transport contract accepts boolean, integer, numeric, string and enum
channels. Each project defines units, ranges, GPIO assignments and outage
behavior. The bundled build profile is for classic ESP32; other boards require
their own matching build profile or a compatible protocol implementation.

Wi-Fi alone cannot make arbitrary, unmodified firmware remotely controllable.
The revised adapter has not yet been compiled or tested on physical hardware.
