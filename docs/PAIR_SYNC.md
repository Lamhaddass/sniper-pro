# Pair synchronization with the chart

The Live Desk pair selector includes previously observed catalog names. The **Sync selected pair with Quotex chart** checkbox is OFF on startup. When enabled, a deliberate selection requests that exact pair, including its OTC suffix, on the chart. The desktop opens the visible currency picker, searches, selects only a unique visible exact match, and reports success only after the chart header confirms the same pair. A different or ambiguous control, an open picker, a user edit, cancellation, timeout, or a changed page prevents confirmation. An old catalog name does not guarantee that the pair is currently available.

Live Desk synchronizes the selected pair. Signal watchlists can contain several pairs and remain monitoring preferences.

In **Signal controls**, enable **Sync trade expiry and candle interval with Quotex** beside the **1M / 5M** selector. The app requests the selected value for both controls and reports success only after it reads both back on the same chart and account. A locked expiry at a different value stops the request before any chart change. If a later step cannot be verified, check both settings in Quotex. A request can have applied only one change by that point.

Local tests use synthetic picker pages, a fake Telegram transport and protected local HTTP requests. On 2026-11-01, two separately selected pairs, AUD/CAD (OTC) and EUR/NZD (OTC), were observed matching in SNIPER and the user-opened Quotex Demo chart after selection. These two checks are not proof of support for every pair, interface version or future layout. When verification fails, check the chart before proceeding.
