# Latest APK audit: confirmed repairs

The audit compares the supported diesel-heater paths with AirHeaterBLE 2.2.000,
Sunster 2.2.000, Booyood 2.2.020, HeatGenie 1.1.1, Sunster Neo 1.1.0,
Warm Drive 1.0.3, Hcalory 3.3.2, Belief/JP 1.074, and ThermoConnect 3.4.0.
JavaScript references name the functions or original source/log locators in the
extracted app bundle. Java references identify the decompiled class and line.
The app establishes wire behavior; replay and mocked-GATT tests establish the
integration's software behavior. These are not new physical heater tests.

## Confirmed repairs and source references

| Finding | Local repair | Evidence and validation |
| --- | --- | --- |
| A01 | Decode extended AA language/unit/altitude values and capabilities separately. Fixed Fahrenheit values remain useful even when the setting is not writable. | AirHeaterBLE 2.2.000 `$c`/`Yc`, Sunster 2.2.000 common decoder, Booyood 2.2.020; packed 0x81/0x84/0xF1 regressions for both AA families. |
| A02 | Give extended AA55 the shared display-unit normalization, native Celsius telemetry, Fahrenheit target encoding, override, and capability gating. | Same shared decoder; tests cover 68F -> 20C, outgoing 20C -> 68, fixed-unit and override behavior, and setup options. |
| A03 | Add HeatGenie fan-only button9 through opcode0x61. Require fresh same-session state5/8 and the app's fault conditions; confirm state8 from F2, not merely an acknowledgement. Five fan speeds map to wire2/4/6/8/10; heat levels remain1–10. Normal Off exits. | HeatGenie1.1.1 `pages/device/device.vue:blowMode`, `heaterCmd`, register32 receive path. Tests cover states/faults, nonce echoes, all fan speeds, ordinary heat speeds, stale data, connection replacement/drop, cancellation, burn-off block, and both connection policies. |
| A04 | Route positively identified Neo/Warm Drive controllers using old FFF1-notify/FFF2-write endpoints into native startup. Shared UUIDs alone still do not imply Neo. | Neo1.1.0 `BlueSearchActivity.java:641–704,768`, Warm Drive1.0.3 `:585–653,725`; both GATT directions and air/water identities tested. |
| A05 | Retry only the read-only BLF modern identity up to five times at two-second timeouts before existing legacy fallback; keep unsupported legacy products unsupported. | Belief/JP1.074 `FirstActivity.java:337–380` and `FirstActivity$13.smali`; lost-first-read tests cover all20 supported product IDs across six profiles, with cancellation and exhaustion checks. No control replay added. |
| A06 | During initial Neo configuration, reject an unconfirmed entered code before caching configuration. Preserve the app's factory-code case, and always clear validation state after timeout/cancellation. Periodic metadata reads remain distinct. | Neo1.1.0 `BlueSearchActivity.java:911–950`, Warm Drive1.0.3 `:811–843`; matching, invalid, zero and factory return cases plus cancellation tested. |
| A07 | Select Hcalory's factory0000 default from positive family identity across supported transports; retain explicit user credentials. Versioned manufacturer evidence can identify the existing FFE0 fallback; ambiguous short records cannot. | Hcalory3.3.2 `x8/a.java:53`, `y9/p.java:179–190`, `h9/u.java:285–339`; all eight numbered identities tested on FFF0/BD39/FFE0; original discovery collision tests retained. |
| A08 | Omit unused PIN fields and stored defaults for positively recognized HeatGenie and Cronus setup. Keep credentials for families that consume them. | HeatGenie1.1.1 connection path; ThermoConnect3.4.0 `b9/m,l`; initial forms and created entries tested alongside existing ambiguous/manual setup tests. |
| A09 | Use the correct per-family backlight choices: AA Off255/1–10,20–100; alternate AA Off200/201–208; CBFF Off0/1–10. Do not clamp encoded values to100. | Sunster2.2.000 pretty JS63085–63128,63693–63702,64485–64510 and64781, confirmed in latest AirHeaterBLE/Booyood. Parser, current labels, selectable options, writes and rejected choices tested. |
| A10 | Extend board-gated ventilation to extended AA55 and update the shared reported-mode label too. Plain AA and unsupported boards stay excluded. | AirHeaterBLE2.2.000 `Yc`, Sunster2.2.000 pretty JS29748–29775; boards3/4/5, unsupported boards, both protocols, and confirmed selector rendering tested. |


## Dependency publication

Publish `diesel-heater-ble 0.3.17` containing these changes before releasing the
integration. The manifest requires `>=0.3.17`. The publication safeguard remains
unchanged and will reject an unpublished dependency. Coordinate that publication
with the other pending 0.3.17 library changes so neither source set is omitted.

## Validation

- Integration suite: 3449 passed; standalone BLE suite: 2666 passed.
- Combined with the pending opt-in connection policy: 3714 integration tests and
  2666 standalone BLE tests passed. This includes additional transactions under
  both persistent and release-between-polls policies.
- MyPy passes for the BLE library; the new Python files pass Ruff and formatting.
  There are no new full-tree Ruff findings compared with unchanged main.
- A locally built wheel matched the three library source modules and resolved
  all 58 integration import references in an isolated environment.
- Existing burn-off, restore, cooldown, priming, cleanup and other protocol
  regression suites remain included. The burn-off controller is unchanged.

The test counts are separate overlapping suites, not unique device counts.

## Changes deliberately left out

No negative-eight-bit temperature heuristic, guessed MaXpeedingRods product
schema, unsupported BLF/legacy profile, missing FDIK-APK behavior, or unverified
Neo water control is added. Capture-dependent questions remain unresolved.
Cryptographic implementations are unchanged, and normal credential checks are
preserved. No live Home Assistant installation or heater command was used for
this repair set.

---

# Remaining confirmed repairs (PR #227)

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
