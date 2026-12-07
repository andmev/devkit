---
worth: later
where: ~/.codex/config.toml [mcp_servers.context7|exa] http_headers_helper; Claude Code user MCP config
added: 2026-12-08
---

The Context7 and Exa MCP servers in Claude Code and Codex get their API key headers from helper
scripts in the old v1 repo (`~/Developer/dev-kit/scripts/mcp-headers/`, `keychain-header`). If that
repo is removed or moved, both servers lose their keys. Move the three small scripts into devkit
(or another stable path) and point both configs at the new path.
