# Connect and share an existing ESP project

1. The platform operator configures the public website, HTTPS API, identity
   service and MQTT broker. Both people use the same public website URL from
   their own internet connections. Localhost and a board's private setup IP are
   not shared internet addresses.
2. Integrate the project's firmware with the protocol in PROJECT_PROTOCOL.md.
   On ESP32 Arduino, `firmware/esp32/project.h` exposes hooks for real channel
   declarations, actual readings and command handling. The default hooks are
   empty: no sensor, pin, control or sample value is assumed.
3. Owner signs in, registers a project with its actual board model, downloads
   its private setup file and gives it only to the trusted board operator.
4. Operator compiles and flashes the integrated firmware for the actual board,
   opens USB Serial at 115200, joins the printed temporary setup Wi-Fi and opens
   `http://192.168.4.1`. Upload the private setup file and enter the board's
   internet Wi-Fi details locally. No Wi-Fi password needs to be shared with the
   remote user. Claim setup expires 15 minutes after issuance.
5. Board claims its registration and publishes its real capabilities and data.
   The workspace shows these declarations; it does not infer wiring. An empty
   adapter shows no channels. Send `s` over USB Serial to reopen setup.
6. Friend signs in at the same website and sends the owner their account ID.
   Owner opens the project, grants view-only or controller access, and can
   remove that access later. Account passwords are never shared.
7. Both users can view the shared project; controllers can send declared output
   values. Verify command acknowledgment and the actual effect on hardware.
8. Delete the private setup file after successful pairing. Rotate credentials
   for lost/expired setup, or revoke the board when access should end.

The transport contract accepts boolean, integer, numeric, string and enum
channels. Each project defines units, ranges, GPIO assignments and outage
behavior. The bundled build profile is for classic ESP32; other boards require
their own matching build profile or a compatible protocol implementation.

Wi-Fi alone cannot make arbitrary, unmodified firmware remotely controllable.
The revised adapter has not yet been compiled or tested on physical hardware.
