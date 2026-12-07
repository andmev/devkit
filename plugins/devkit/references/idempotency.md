# Idempotency rules

Use these rules for any call that can run twice: payments, refunds, webhooks, queue consumers,
retried requests. Adapted from addyosmani/agent-skills (MIT).

## Key

- Build the key from the intent (for example `order:<id>:capture`), not from the attempt.
- Do not make a random UUID per retry. A new key on each retry defeats the purpose.

## Claim

- Claim the key atomically. Let a `UNIQUE` constraint in the database pick the winner.
- Never check first and then act. Two requests can pass the check at the same time.
- Same key with a different payload: return 422.
- Same key while the first call is in flight: return 409 or 202. Never let the second call run.
- Same key after the first call finished: return the stored result.

## External calls

Every external call has three outcomes: success, failure and unknown (time-out, crash).
- Record the intent (the key and the state `pending`) before the call.
- On unknown, ask the provider for the state, or retry with the same key. Do not assume failure.
- Record the result after the call.

## Retention

- Keep keys longer than the longest retry chain. Count queue retries and DLQ replay.
- Delete a key only after that time has passed.

## Review checks

- A random key per attempt.
- A `SELECT` then `INSERT` with no unique constraint.
- A side effect that runs before the intent is recorded.
- A key that expires before a DLQ replay can reach it.
