# Per-device BLE operation locking

Each heater coordinator serializes polls, control writes and recovery for that heater. Other heaters can operate concurrently, and Home Assistant's Bluetooth stack still manages connection capacity.

The integration keeps successful GATT sessions and notification subscriptions open between polls. AirHeaterBLE establishes the AA66 Encrypted connection, enables notifications, reads status, synchronizes the clock and continues polling on the same session. Its native write path uses the existing GATT connection. Connection teardown is a separate operation. The lock also preserves HeatGenie's passive F2 reports, Hcalory authentication, Warm Drive and Sunster Neo initialization, Sunster CBFF recovery, and Cronus record polling.

Nested calls in the same asyncio task share ownership. The coordinator's connect and query deadlines run in that task. Deferred refreshes run after release, and cancelling a waiter leaves the active operation's refresh intact.

Hardware paths take the device lock before the burn-off state lock. This keeps restoration and the subsequent shutdown attempt together, including the retry path for an unconfirmed shutdown. Timer start and duration writes also share a device operation. Recovery and unload use the same device lock.

Credit to @wlatic for the scheduler and original AA66 Encrypted release implementation in [PR #155](https://github.com/Spettacolo83/homeassistant-diesel-heater/pull/155).

## Optional idle release

**Bluetooth connection policy** is available on every Diesel Heater entry and defaults to **Persistent**. **Release between polls** disconnects after a complete poll or control operation. The periodic interval is 60 seconds. Active burn-off retains the connection and normal interval. Cooldown retains normal polling and releases the link after each read. A queued control readback stays on the current link until the follow-up poll completes.

Every reconnect uses the existing protocol startup and authentication. Controls require a fresh native status before writing. AA55 and AA66, including their encrypted variants, require a status frame. ABBA and CBFF use their respective status requests and response checks. Hcalory reconnects and authenticates where required. HeatGenie re-establishes F2 reporting. Cronus reads a complete record snapshot. DZ06 Neo and Warm Drive rerun their settings and configuration reads.

Idle disconnect preserves the last validated state and clears connection-scoped authentication and receive state. Late notifications from a released client are ignored. Failed or unconfirmed disconnects retain their handle and block replacement until cleanup succeeds. Mandatory startup writes still run on reconnect.

No live device was commanded during validation. An unplugged BLE link cannot receive unsolicited reports, so updates and faults may appear at the next poll. Coverage is for the protocols present in the upstream integration at the base of this change.

Run `pytest tests/test_ble_operations.py tests/test_connection_policy.py -v` for scheduler, reconnect, status, cancellation and cleanup regressions.
