# Sources of the reference rules

| Repo | Commit | Date | Used in |
|---|---|---|---|
| addyosmani/agent-skills | 57d90c8b288b6d87787e6451f24af6e095ef4488 | 2026-12-02 | planning, development, quality, performance, security |
| anthropics/claude-quickstarts | 4a4224bdf0e9cfb3332167b69c90457403813625 | 2026-11-06 | planning, development, quality |
| anthropics/knowledge-work-plugins | 93a4bd1e3f6d2fcdb8a826e036fe4a2c2fa006c6 | 2026-12-03 | planning, development |
| wshobson/agents | e66c24f24d475dff3d34cc3042038b4003ced44e | 2026-12-02 | planning, development, quality, performance |
| msitarzewski/agency-agents | dca2ec4dfad654e7e0b355786aa79566ecdeb7d1 | 2026-12-03 | planning, development, quality, security |

Commit and date: `git log -1 --format='%H %cs'` in each clone, read on 2026-12-06.
From anthropics/claude-quickstarts only `autonomous-coding/` was used. From
anthropics/knowledge-work-plugins only `engineering/` was used.

## Licences

- addyosmani/agent-skills: MIT (Copyright (c) 2025 Addy Osmani).
- anthropics/claude-quickstarts: MIT (Copyright (c) 2023 Anthropic).
- anthropics/knowledge-work-plugins: Apache License 2.0.
- wshobson/agents: MIT (Copyright (c) 2024 Seth Hobson).
- msitarzewski/agency-agents: MIT (Copyright (c) 2025 AgentLand Contributors).

Rules are rewritten, not copied. Short phrases are quoted with credit.

## How to update

For each row, list the repo commits since the recorded SHA (`gh api repos/<repo>/commits?sha=<default>`
or a shallow clone). Read the new commits, decide which rule changes matter, update the matching
reference file, then write the new full SHA and its date into the row.
