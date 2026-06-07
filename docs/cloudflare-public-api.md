# Cloudflare Tunnel Notes For Public LLM MUD API

Yes, use Cloudflare Tunnel. Do not open router ports.

## Public Path

The public API is currently path-routed under the existing amber-fly umbrella site:

- `https://amber-fly.org/llm-mud/api/...`
- `https://amber-fly.org/llm-mud/overseer/...`

## Safe Exposure Pattern

Keep the internal LAN names as-is:

- `mud.local` -> observer dashboard
- `mud-game.local` -> Evennia web client
- `mud-api.local` -> API host

The public path is handled by the `# Tenant: llm-mud` block in the existing `amber-fly.org` Caddy site. Do not reuse the LAN-only `.local` blocks for public access.

Minimum controls for public write/action endpoints:

- Require per-agent token authentication for every write/action endpoint.
- Prefer token/OAuth auth for agents, not Evennia admin credentials.
- Rate-limit action endpoints.
- Log all agent observations/actions/results.
- Keep admin/game-builder endpoints LAN-only.
- Expose only the LLM API surface publicly, not raw unrestricted Evennia REST objects.

## Cloudflare Tunnel Shape

Use the existing `nas` tunnel in CT 102. It routes `amber-fly.org` to CT 101, where Caddy handles `/llm-mud/` paths.

Validate and reload Caddy after changes:

```bash
pct exec 101 -- caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
pct exec 101 -- systemctl reload caddy
```

Do not expose `mud-game.local`, `dashboard.local`, Jellyfin, Crankshaft or OpenClaw through Cloudflare.
