#!/bin/sh
# Install the MCP header helpers to a stable path that does not depend on any checkout:
#   ~/.config/devkit/bin/keychain-header
#   ~/.config/devkit/bin/mcp-headers/{context7,exa}
# Claude Code (`headersHelper` in ~/.claude.json) and Codex (`http_headers_helper` in
# ~/.codex/config.toml) point at the files in mcp-headers/. The API keys stay in Keychain.
set -eu
src="$(cd "$(dirname "$0")" && pwd)"
dst="${HOME}/.config/devkit/bin"
mkdir -p "$dst/mcp-headers"
install -m 0755 "$src/keychain-header" "$dst/keychain-header"
for f in context7 exa; do
    install -m 0755 "$src/mcp-headers/$f" "$dst/mcp-headers/$f"
done
echo "installed to $dst"
