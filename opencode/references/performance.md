<!-- Reference rules: performance. Not loaded by default. Read when a task needs it (devkit D26). Source: andmev/dev-kit v1 plugins/kit/skills/eng-performance/SKILL.md @ origin/main; built from agency-agents, wshobson/agents, anthropics/knowledge-work-plugins, anthropics/claude-quickstarts, addyosmani/agent-skills. -->

# Engineering performance — measure, change, verify

Severity: CRITICAL / MAJOR / MINOR, as in the devkit exec review.

## 1. Measure first

- Do not optimize without a measurement. Take a baseline before the change.
- Use the same method before and after: same command, same data, same environment.
- Run the measurement more than once. Note the spread.
- Keep the change only when the gain is larger than the noise. Revert it otherwise.
- Do not optimize code that no user path reaches.
- Log every attempt, also the reverted ones, in the PR body or in the commit message:
  `idea | baseline -> result | verdict (keep / revert)`.
- A review finding on performance needs the evidence: the query plan, the loop bound, the
  bundle size or a measured time. A guess is not a finding.

## 2. Database and SQL

- N+1: a query inside a loop over rows. Replace it with one query (`IN (...)`, a join) or
  one batch call.
- Unbounded query: every list query needs `LIMIT` or pagination. Prefer keyset pagination
  (`WHERE id > ? ORDER BY id LIMIT ?`) over a large `OFFSET`.
- Index: each `WHERE`, `JOIN` and `ORDER BY` column on a large table needs an index.
  Check with `EXPLAIN QUERY PLAN`. `SCAN` on a large table is a defect. `SEARCH ... USING INDEX`
  is good.
- A new index is a migration. Apply the migration rules of the project. A write-heavy table pays
  for each index.
- Batch writes: use one batch call or one multi-row statement, not one request per row.
- Select only the columns you need. Avoid `SELECT *` on wide tables.
- On a hosted database, rows read can count toward limits and billing, not only rows returned. A
  full scan costs a read per row. Check the current limits and pricing in the provider docs
  before you state a number.
- Do not call the database in a loop with `await` when the calls are independent. Batch them.

## 3. Server hot paths

- CPU time per request can be limited. Heavy synchronous work (big JSON parse, crypto, tight
  loops) belongs in a queue or a background job, not in the request path.
- No blocking work at module scope. No mutable request state at module scope.
- Stream large bodies (`response.body`, `TransformStream`). Do not `await response.text()` or
  `.json()` on unbounded data.
- Run work after the response (logging, cache writes, analytics) with the platform's
  after-response API, not in the request path.
- Cache what changes rarely: a response cache, a key-value store for read-heavy small data. Set a
  TTL.
  Name the invalidation path, or accept stale data on purpose.
- Use the platform's direct bindings or clients, not its public REST API, from server code.
- Independent subrequests: run them with `Promise.all`. Dependent ones stay sequential.
- Many sequential queries to one regional database: check where the code runs.
- Deep work: use the profiler of the platform, as the stack rules say.

## 4. Front end

- Check the build output for bundle size before and after. Name the big dependencies.
- Split by route. Load heavy libraries on demand (`import()`).
- Images: right size, modern format, `width` and `height` set, `loading="lazy"` below the fold.
- Core Web Vitals (LCP, INP, CLS): measure with Lighthouse or field data. Do not state
  thresholds from memory. Check them at `https://web.dev/articles/vitals`.
- Avoid layout shift: reserve space for images, embeds and late content.
- Lighthouse CI: `npx --package=@lhci/cli lhci autorun`. The unscoped package `lhci` is wrong.
- Deep work: use a web performance audit skill, if one is installed.

## 5. Reporting a performance finding

- Give `path:line`, the cost (queries per request, rows read, bytes, ms) and the trigger input.
- Say which path is hot and why. A once-a-day job is not a hot path.
- Severity: a defect on a hot path is at least `major`.

## Review checklist: performance

- Each list query has `LIMIT` or pagination.
- No query or `await` inside a loop over rows or items.
- Each new `WHERE`/`ORDER BY` column is indexed, or the table is small (say how small).
- Writes are batched.
- No unbounded body buffered. No module-scope blocking or mutable request state.
- After-response work uses the platform's after-response API.
- Front-end change: bundle size compared with the base.
- Any claimed gain has a baseline and an after-measurement. Reverted attempts are logged.

## When a performance review is needed

Run it only when the diff touches one of these:

- SQL, migrations, database calls or ORM queries (`*.sql`, `migrations/`, `db/`, `.prepare(`, `.batch(`).
- A loop, `map`, `reduce` or recursion over data that can grow.
- A server hot path: request, scheduled or queue handlers, middleware.
- Cache, key-value store, object store or streaming code.
- A trigger that the stack rules add.
- The front-end bundle: `package.json` dependencies, bundler config, route or entry files,
  images and fonts.
- A change whose spec names a speed goal.

Skip it for docs, tests only, copy changes and config with no runtime effect. Note the skip in
the merged file.

Sources: see sources.md.
