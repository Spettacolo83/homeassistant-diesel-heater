# Per-device BLE operation locking

Each heater coordinator serializes polls, control writes and recovery for that heater. Other heaters can operate concurrently, and Home Assistant's Bluetooth stack still manages connection capacity.

The integration keeps successful GATT sessions and notification subscriptions open between polls. AirHeaterBLE establishes the AA66 Encrypted connection, enables notifications, reads status, synchronizes the clock and continues polling on the same session. Its native write path uses the existing GATT connection. Connection teardown is a separate operation. The lock also preserves HeatGenie's passive F2 reports, Hcalory authentication, Warm Drive and Sunster Neo initialization, Sunster CBFF recovery, and Cronus record polling.

Nested calls in the same asyncio task share ownership. The coordinator's connect and query deadlines run in that task. Deferred refreshes run after release, and cancelling a waiter leaves the active operation's refresh intact.

Hardware paths take the device lock before the burn-off state lock. This keeps restoration and the subsequent shutdown attempt together, including the retry path for an unconfirmed shutdown. Timer start and duration writes also share a device operation. Recovery and unload use the same device lock.

Credit to @wlatic for the scheduler and original AA66 Encrypted release implementation in [PR #155](https://github.com/Spettacolo83/homeassistant-diesel-heater/pull/155).

## Experimental AA66 Encrypted release policy

In the device's configuration options, **Bluetooth connection policy** defaults to **Persistent**. **Release between polls** is an explicit experimental choice, enforced at runtime only after status identifies **AA66 Encrypted (protocol mode 4)**. Unknown controllers and every other protocol retain persistent connections, even if that option is stored. This is not a general APK-family capability claim.

The periodic polling interval is 60 seconds and releases its GATT connection after the outer poll/control sequence finishes. Controls reconnect immediately and require a fresh status read before evaluating guards or sending settings. Nested timer and burn-off writes remain one operation. During active burn-off, the connection and normal poll interval are retained. Intentional release retains validated values and the native clock-sync marker; real poll/transport failures retain upstream stale-data/error handling and reset the marker. Explicit clock sync remains available. Persistent protocol initialization, notification lifetimes and timeout budgets remain unchanged.

Cleanup is bounded and shielded through repeated cancellation. A disconnect error, timeout or still-connected client retains its handle; another connection cannot replace it until cleanup confirms release. Unload cancels its owned writers before waiting for the operation lock.

A confirmed disconnect frees the occupied connection slot for other devices; it does not reserve a slot or increase simultaneous proxy capacity. Home Assistant/Bleak still selects adapters. Historical AA66 hardware observations cover status polling and idle slot release only: active controls, burnoff and long-term behavior need hardware validation for each controller. The new option itself has mocked regression coverage and has not been enabled or deployed to a live installation. Keep persistent mode for unvalidated hardware; no other protocol is eligible.

Run `pytest tests/test_ble_operations.py tests/test_connection_policy.py -v` for complete production-class regressions with fake transport, including repeated protocol polls, valid passive F2 delivery, CBFF recovery, same-device exclusion, different-device concurrency, cancellation, callback ownership, cross-task refresh, direct select writes and burnoff/maintenance ordering. No real heater commands are issued by tests.
