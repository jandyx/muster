## 1. Preserve current behavior
- [x] 1.1 Cover the existing watcher's silence, context and completion behavior in offline runner tests, reusing existing cases.
- [x] 1.2 Add explicit user configuration validation and canonical repository matching. Verify disabled, malformed, unlisted and ambiguous cases never access advisor credentials or the network.

## 2. Detect and encode candidates locally
- [x] 2.1 Pair structured tool events and detect repeated failures within a bounded window. Test unrelated operations, intervening edits, incomplete pairs and unsupported streams.
- [x] 2.2 Build and validate the event allowlist. Assert the complete serialized payload with synthetic fixtures, including secret-like input that must never cross the boundary.

## 3. Add optional scoring
- [x] 3.1 Use the dedicated credential and existing Go quota parser. Test stale and missing snapshots, each reserve threshold, rate limits and unexpected billing with stubbed responses.
- [x] 3.2 Reserve attempts across concurrent watchers and restarts. Enforce the per-task cap and timeout without delaying the normal watcher.
- [x] 3.3 Validate model and answer fields, discard stale replies and honor mid-run opt-out. Keep only local evaluation data outside repositories. Verify no new alerts or worker actions.

## 4. Document and verify
- [x] 4.1 Document consent, payload, provider terms, shared allowance, overage risk and rollback in setup guidance, README and safety guide.
- [x] 4.2 Run all repository checks and strict OpenSpec validation. Confirm the default path works without a key or external service.
- [ ] 4.3 Evaluate the pilot locally against both baselines on approved data. Require a separate proposal before any live alerts or additional data use.
