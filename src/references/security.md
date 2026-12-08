<!-- Reference rules: security. Not loaded by default. Read when a task needs it (devkit D26). Source: andmev/dev-kit v1 plugins/kit/skills/security/SKILL.md @ origin/main; built from agency-agents, wshobson/agents, anthropics/knowledge-work-plugins, anthropics/claude-quickstarts, addyosmani/agent-skills. -->

# Security rules

Treat every value from outside the server code as hostile: request body, query, headers, cookies,
webhooks, queue messages, third-party APIs, files and model output. Trust follows who wrote a
value, not which channel delivered it.

{{if:claude}}
The devkit project permissions (store `permissions.md`, `.claude/settings.local.json` deny rules) block dangerous commands. These rules
{{end}}
{{if:kiro}}
The devkit project permissions (store `permissions.md`, `~/.kiro/workspace-roots/<sha256(project path)[:16]>/permissions.yaml` deny rules) block dangerous commands. These rules
{{end}}
{{if:opencode}}
The devkit project permissions (store `permissions.md`, deny rules in `~/.config/opencode/devkit/rules.json` that the devkit plugin enforces) block dangerous commands. These rules
{{end}}
cover the code.

## Part 1. Rules while coding

### Auth and access
- Check authorization on the server for every object, not only authentication. Load the object
  with the owner in the query: `WHERE id = ? AND owner_id = ?`.
- Return 404 for an object of another owner. Do not return 403: it confirms that the id exists.
- Never authorize on a field that the client can edit: a role in the body, a header that the
  client sets, `user_metadata`, a hidden form field, a claim in local storage.
- Read the role from a server-side source (a database row, a signed session, a server-only claim).
- Check session and signing secrets at startup. If a secret is missing or empty, fail closed.
- Compare secrets and signatures in constant time (Web Crypto). Make tokens with
  `crypto.getRandomValues()` or `crypto.randomUUID()`, never `Math.random()`.
- Store a password only as a slow, salted hash (for example PBKDF2). Pick the iteration count
  from current guidance and check the CPU time per request. Run the hash test in the real
  runtime or its emulator. Never store, log or return it in plain text.
- Session cookies: `HttpOnly`, `Secure`, `SameSite=Lax` or `Strict`, a bounded `Max-Age`.
  Do not keep auth tokens in `localStorage`. A state change with cookie auth needs a CSRF defense.
- Verify the signature of each webhook before you parse its body.

### Input and injection
- SQL: use prepared statements with bound parameters only. Never build SQL with template strings or `+`.
  For a dynamic column or sort order, map the input to an allowlist of fixed names.
- Validate at the boundary with a schema (shape, lengths, enums, formats). Reject with 4xx.
  After that, use only the parsed, typed value.
- Encode output. Use the framework's escaping. Do not use `dangerouslySetInnerHTML`, a raw-HTML
  directive or `innerHTML` with input unless an allowlist sanitizer runs first.
- Paths and object-store keys: never join user input into a path or key without a check. Reject `..`,
  absolute paths and encoded separators. Resolve the path, then check that it stays under the root.
- Redirects: allow only relative paths or hosts on an allowlist.
- Error bodies are generic. Stack traces and SQL errors go to the logs only.

### Secrets
- Never put a secret in code, in plain config variables, in logs, in error text or in a URL.
- Set secrets with the platform's secret store. Keep local values in a gitignored file.
- A variable with a client prefix reaches the browser: for example `PUBLIC_`, `VITE_`,
  `NEXT_PUBLIC_`. Put only publishable values there.
- A leaked secret is burned. Rotate it at the provider first. Deleting it from the code or the
  history does not un-leak it.
- When you report a secret, give the file and the type. Never print the value.

### Server-side fetches (SSRF)
- For a URL that the user influences, allowlist the scheme (`https:`) and the host.
- A check before the fetch is not enough: DNS rebinding and redirects can change the target
  after the check. Use `redirect: "manual"` and check each hop again. Never follow a redirect to
  a private, loopback, link-local or metadata address.
- Set a time-out and a size limit on each outbound fetch.

### Money and retries
- Never take an amount, a price or a currency from the client. Compute it on the server.
- For payments, refunds, webhooks and queue consumers, follow
  `idempotency.md`.

### Destructive operations on derived paths
- A delete, move or overwrite whose target comes from input, config or another process needs
  all of these: the resolved target is under an allowlisted root; it is at least one level below
  that root; the code never falls back to a broader default.
- On a failed check, log the rejected target and stop.

### Supply chain
- Before you add a dependency, check the name for typosquats, the owner, the release age and any
  install script. A new `preinstall`, `install` or `postinstall` script needs review.
- Never run `npm audit fix --force`. Upgrade one package at a time and run its tests.
- Triage audit findings by reachability: runtime, build, test or deploy path.
- Record each deferred finding with the reason and a review date.
- An audit finds only known advisories. It does not prove that a new package is safe.

### CI
- In GitHub Actions, pass workflow inputs and event fields through `env:`. Never put
  `${{ github.event... }}` or `${{ inputs... }}` inside a `run:` script (shell injection).
- Give each workflow the least `permissions:` it needs.

### Personal data
- Hold only the fields that a stated purpose needs. Give each store a retention limit and a
  working delete path (GDPR). Include caches, logs and analytics copies.
- Keep personal data out of logs, analytics and model prompts.

### Model output (only when the code calls an LLM)
- Treat model output as untrusted input. Never pass it to SQL, a shell, `eval`, HTML or a path
  without validation and encoding.
- The system prompt is not a security boundary. Check permissions in code. Validate each tool
  argument. Keep secrets and other tenants' data out of the context.

### After a security fix
- Add a regression test that fails before the fix and passes after it. Run it on both.

### Platform specifics
- Platform patterns (secrets, crypto, bindings) are in the stack rules. For a bot check on a
  public form, verify the token on the server, never only in the browser.

## Part 2. Review checklist: security

Walk each item against the diff. Report only a defect with a real exploit path.

1. Each new route, action or query checks the owner of the object. Another owner gets 404.
2. No authorization reads a client-editable field.
3. Each SQL query uses bound parameters. No SQL is built from strings.
4. Input is validated at the boundary. Output is encoded. No raw HTML from input.
5. No path, object-store key or redirect target is built from unchecked input.
6. No secret is in code, `vars`, logs, errors, URLs or a client-prefixed variable. A leaked
   secret has a rotation step.
7. User-influenced fetches use a host allowlist, a manual redirect check and a time-out.
8. Amounts come from the server. Retried money calls follow the idempotency rules.
9. Destructive operations on derived paths pass the root, depth and no-fallback checks.
10. Dependency changes: no new unreviewed install script, no forced audit fix, no typosquat.
11. Workflow files pass inputs through `env:`, not `${{ }}` inside `run:`.
12. New personal data has a purpose and a retention limit. It does not reach logs.
13. Model output is validated before it reaches a sink.
14. A security fix has a regression test that failed before the fix.

### How to report a finding
- Show the line (`path:line`), the exploit path (who sends what, and what they get) and the fix.
- Name the category. You may add the OWASP Top 10:2025 ID with its year, for example
  `A01:2025` Broken Access Control (includes SSRF), `A03:2025` Software Supply Chain Failures,
  `A05:2025` Injection, `A07:2025` Authentication Failures.
- On a heuristic check, prefer a false negative to a false positive. Do not flag a publishable
  key (for example a bot-check site key) as a secret.
- Never report a "% secure" score or a claim of compliance.
- Zero findings is a valid result.

Sources: see sources.md.
