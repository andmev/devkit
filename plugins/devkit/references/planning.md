<!-- Reference rules: planning. Not loaded by default. Read when a task needs it (devkit D26). Source: andmev/dev-kit v1 plugins/kit/skills/planning/SKILL.md @ origin/main; built from agency-agents, wshobson/agents, anthropics/knowledge-work-plugins, anthropics/claude-quickstarts, addyosmani/agent-skills. -->

# Engineering rules: planning

Use these rules when you write or review `spec.md` and `plan.md`. The formats are in
`spec-format.md` and `plan-format.md`. These rules add to them.

## Spec

- Turn each vague goal into a number or an observable result. "Faster" becomes "p95 < 300 ms on
  `/events`". "Works" becomes a command with an exit code.
- Write each acceptance criterion so that a command, a query or a browser step can prove it.
- Write `## Boundaries` with three lists:
  - **Always**: do without asking (run targeted tests, follow the project rules).
  - **Ask first**: needs the user: production, money, real-data delete, an open product
    decision (see the project permissions). A Pre-decision settles a dependency or a dev migration.
  - **Never**: forbidden (secrets in code, edits outside the scope, production actions).
- Write `## Out of scope (deferred)`. Name each item and say why it waits. Record each deferred
  item that matters with the devkit `backlog` skill (store `backlog/`).
- Put a version in the spec title: `# Spec: <task> v1`. Raise it when the goal changes.
- Do not edit a shipped spec. Write a delta `SPEC-<change>.md` with: Status, Current behaviour,
  New behaviour, Success criteria, Boundaries. Fold the delta into the main spec after the change
  ships.
- When a decision changes, change the spec first. Then change the plan. Then change the code.
- Write a Pre-decision for each likely surprise. Use the form "If X, then Y".

## Plan

- Name the source spec at the top: `Spec: tasks/<task>/spec.md`.
- Slice vertically. One package gives one working path through all layers (route, logic,
  database, UI). Do not make a package per layer.
- Write these fields for each package:
  - **Objective**: one sentence.
  - **Owned files**: the files only this package edits.
  - **Interface contracts**: the types, routes, tables or events that other packages use. Give
    the exact shape. A package that consumes a contract does not change it.
  - **Acceptance criteria**: observable, with the command that proves each one.
  - **Scope boundaries**: what the package must not touch.
- Prefer 2-4 large packages. One package is the default. Split only when files and tests are
  independent.
- Split a package when its title has "and" or it has more than 3 done criteria.
- Make the package graph wide and shallow. Few `Blocked by` links. Name the critical path (the longest
  chain) in the plan.
- Two parallel packages never share an owned file. Put shared files in an earlier package.
- Freeze the acceptance criteria when the user approves the plan. Nobody edits, removes or
  reorders them. Only the status changes: open, running, done, parked.
- When a criterion is wrong, do not edit it. Park the package. Record the change as a scope
  change with its author and date. Keep the original text.
- Give each package a Verify command with a real, targeted test. No full suites in the plan.
  CI runs those.

## Decisions

- Give 3 options only where the choice is unclear. Mark the recommended one.
- Write each real decision as an ADR line with Consequences:
  - **Easier**: what this choice makes simple.
  - **Harder**: what it makes costly.
  - **Revisit**: the event that makes us decide again (a limit, a date, a metric).
- Do not give options for a clear decision. Do not plan for "later" features.

## Schema migrations

- Apply this split only to a migration that changes or removes a column or table that live code
  reads. An additive migration needs no split. Split a risky schema change (rename, drop, type
  change, backfill) into three packages, in order:
  1. **Expand**: add the new column or table. Old code keeps working.
  2. **Backfill**: copy the data in batches. Make it safe to run twice.
  3. **Contract**: remove the old column after the new code runs. Make it a later task, after the
     expand deploy.
- Record a rollback point before a migration: a point-in-time bookmark of the database or an export.
- Prove the restore on a disposable or local database. Name the command. A restore on a shared
  dev database is `Red:`.
- A migration that deletes or rewrites data needs the user's yes (risky change). Mark the task as risky unless
  it runs only on dev.
- Mark a migration package `model: opus`.

## Deploy and rollback

- Decide the rollback triggers in the plan, before the deploy. Give each one a number:
  - the error rate (for example 5xx above 1% for 5 minutes);
  - the latency (for example p95 above 2x the baseline);
  - one key flow that must work (for example "buyer pays", checked by a browser step).
- Write the rollback step for each trigger: the deploy tool's rollback, a flag off, or a restore.
- A deploy plan without triggers is not complete.

## Checklist for plan-review

- Each requirement in `brief.md` maps to a package.
- One package unless the packages are truly independent. No "for later" scope.
- Each criterion is measurable and has a proving command.
- Boundaries (Always / Ask first / Never) and Out of scope (deferred) exist.
- The plan names its source spec. The spec title has a version.
- Each package has objective, owned files, contracts, criteria and scope boundaries.
- No "and" in a title. No package with more than 3 done criteria. No layer-only package.
- Parallel packages share no file. The critical path is named.
- Each Verify command is targeted and real. No coverage target. No full suite.
- Each risky schema change (rename, drop, type change, backfill) follows expand, backfill,
  contract. Each migration has a rollback point.
- Rollback triggers have numbers and are set before deploy.
- Each unclear decision has 3 options and Consequences (easier, harder, revisit).
- Nothing in the plan edits a frozen criterion.

Sources: see sources.md.
