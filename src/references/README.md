# Reference rules (enhancers, not standard)

These rules are NOT loaded by default (devkit decision D26). Read the matching file when a task
needs it, for example "do performance testing" -> `performance.md`, "review auth" -> `security.md`.

| File | Use it for |
|---|---|
| `planning.md` | specs and plans: criteria, boundaries, slices, migrations, rollback |
| `development.md` | implementation: orient first, Prove-It bug fixes, RED tests, real boundaries |
| `quality.md` | review: what a real finding is, severity, merge of findings |
| `security.md` | auth, input, secrets, data exposure |
| `performance.md` | measure first; SQL, server hot path and bundle rules |
| `idempotency.md` | side effects that can run twice (retries, webhooks) |
{{if:claude,kiro}}
| `routing.md` | the route of each prompt; the exception: the SessionStart hook loads it in every session (D28) |
{{end}}
{{if:opencode}}
| `routing.md` | the route of each prompt; the exception: the devkit plugin loads it in every session (D28) |
{{end}}
| `sources.md` | where the rules come from (5 repos, commits, licenses) |

`cc-thingz-LICENSE` is the MIT license of the files copied from umputun/cc-thingz (see NOTICE).
