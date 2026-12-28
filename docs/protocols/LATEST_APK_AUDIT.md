# Remaining confirmed audit repairs

## Remaining findings repaired with PRs #202 and #224

This follow-up was validated locally with #202 at fa362fa and #224 at a91daaa.
The standalone main-based branch also passed 6,054 tests. It does not represent a new hardware test or publication.

- Reconnect backoff runs before the bounded connection attempt, so a 20/40-second
  retry delay cannot exhaust the 20-second connection budget before BLE connect.
- Belief/JP poll failures now enter the shared failure/recovery accounting, and a
  successful poll resets that count. Unload completes shutdown even if saving
  fuel data raises or is cancelled. Missing recovery dependencies, failed adapter
  enumeration and cancelled adapter recovery still clean up the client.
- A stored Neo password can be repaired after an unsuccessful first setup,
  without requiring metadata that only successful setup can save. This does not
  expose Neo settings on a validated different family.
- A failed required Hcalory password handshake aborts setup/control. Hcalory
  3.3.2 sources/r2/a.java:26-45 explicitly distinguish failed and successful
  authentication results. The existing variant selection and required-handshake
  compatibility path remain intact; no authentication shortcut was added.
- AA replies must match the requested value for fields established by the app:
  mode, power, setpoint and extended settings. AirHeaterBLE 2.2.000
  common/bluetooth/parseBluetoothData.js:294 (Kc) reads power3, mode8 and
  target/gear9/10. The shared :448 (Yc) handler reads packed settings26/27/30,
  tank28, pump29, auto31, offset34, backlight36 and timer21-25. Command number
  alone cannot confirm those changes. Unknown power values cannot confirm Off.
  Clock write acknowledgements retain their existing separate readback handling;
  no undocumented reply fields or legacy configuration replies were invented.
- FDIK level/mode controls require solicited DD feedback. Relative steps first
  read the current mode/value, send one control and confirm the changed value.
  An immediate echo or a BD-only poll cannot confirm a level or mode write.
  Credit: Menno000's retained fdik_heater PROTOCOL.md, command/reply tables,
  MainActivity$mReceive$1.onReceive references and measured A5.0 corrections.
  The vendor APK itself remains unavailable; this is attributed source/capture
  evidence, not a claim that we decompiled that APK.
- Climate and power-switch actions propagate failed power writes. Accepted
  deferred burn-off shutdown remains distinct from immediate power-off.
- HeatGenie fan-only state8 is presented as Fan only rather than Off, with the
  existing APK-backed fan-only command and all its safety guards from #224.
  Evidence: HeatGenie 1.1.1 pages/device/device.vue:blowMode/heaterCmd and the
  register32 receive path cited above.
- ABBA retains reported gear0. AirHeaterCC 1.2.0 app-service.js, equipment store
  B callback (gear assignment at UTF-8 byte286015), assigns parsed status byte6
  directly, with zero remaining zero. Control validation still rejects zero as
  a starting level for relative commands.
- README clock support and fuel examples, Hcalory level documentation, missing
  service/abort UI strings and root package metadata now match the implementation.
  Existing translated text is preserved; new missing entries use English.
- Ruff lint/format checks are clean across their configured paths and no longer
  continue on error. The separate pre-existing integration-test CI policy and
  the BLE publication safeguard are unchanged. Duplicate test-class names were
  corrected so both classes are collected.

Validation: the combined integration/BLE run passed 6,563 tests. The final
59-case follow-up regression file also passed, including two subsequently added
setup-authentication failures under both connection policies. These counts
overlap. MyPy passes; the local 0.3.17 wheel matches package source byte for byte
and all integration imports resolve after isolated installation. No Home
Assistant instance was restarted, installed or controlled.

Still left out: manual MXR enrollment without the product advertisement has no
verified replacement for product/transport identification. No guessed schema,
negative-temperature heuristic or other capture-dependent protocol change was
added. The library version and manifest requirement are aligned to BLE 0.3.17. It still needs publication with both pending source sets before
an integration release; its guard was not bypassed.
