---
name: adguard
description: Query and manage AdGuard Home DNS (and the unbound resolver behind it) - query log, why a domain is blocked or allowed, stats, filtering rules and lists, DNS rewrites, clients, blocked services, upstreams and cache. Use for DNS resolution problems, ad/tracker blocking, or local DNS records.
allowed-tools: Bash("${CLAUDE_SKILL_DIR}/scripts/adguard" get *), Bash(jq *), Bash(dig *)
---

# AdGuard Home

Site specifics (where AdGuard runs, its upstream, which clients are named, rewrite
conventions) are in `${CLAUDE_SKILL_DIR}/site.local.md`; read it first if it exists. The
compose stack is in `dns/` of this repo. **This is usually the LAN's only resolver**: a bad
change takes name resolution down for everything, including this API's own hostname.

## Calling the API

```sh
A="${CLAUDE_SKILL_DIR}/scripts/adguard"
$A get <path> [key=value ...]      # base is $ADGUARD_URL/control
$A post <path> --data JSON
```

Auth is HTTP basic. Output is compact JSON, redacted.

## Common reads

| Need | Call |
|---|---|
| Up, version, protection on? | `get /status` |
| Why is X blocked/allowed? | `get /filtering/check_host name=<fqdn>` (add `client=<ip>` for per-client rules); `.rules[].filter_list_id` 0 means the custom user rules |
| Recent queries | `get /querylog limit=50 search=<domain or client ip>` ; blocked only: `response_status=blocked` |
| Stats | `get /stats` (top clients/domains, counts) — cut with jq |
| Filter lists, user rules | `get /filtering/status` — jq `.filters[] | {id,name,enabled,rules_count,last_updated}` and `.user_rules` |
| Rewrites (local records) | `get /rewrite/list` |
| Clients | `get /clients` |
| Blocked services | `get /blocked_services/get` (IDs and schedule). Never `get /blocked_services/all` without jq: it is ~300 KB of icons. |
| Upstreams, cache, DNSSEC | `get /dns_info` |
| Access lists | `get /access/list` |

Checked against AdGuard Home v1.0 (2026-12). Querylog rows are large: `| jq -c '.data[] | {time, client, q: .question.name, t: .question.type, reason, status, ms: .elapsedMs}'`.

Check resolution directly: `dig +short <name> @<adguard ip>` (IP in `CLAUDE.local.md`).

## Changes

Ask the owner first, naming the exact rule or record.

- Rewrite: `post /rewrite/add --data '{"domain":"<fqdn>","answer":"<ip or cname>"}'`;
  remove with `post /rewrite/delete` and the same body; change with
  `put /rewrite/update --data '{"target":{...old},"update":{...new}}'`.
- User rules: **`post /filtering/set_rules` replaces the entire list.** Read
  `/filtering/status`, append to `.user_rules`, and send the whole array back:
  `--data '{"rules":[...]}'`. Allow syntax: `@@||example.com^`; block: `||example.com^`.
- Refresh lists: `post /filtering/refresh --data '{"whitelist":false}'`.
- Clear cache: `post /cache_clear`.
- Clients: `post /clients/add`, `/clients/update` (`{"name":..,"data":{..}}`), `/clients/delete`.

Ask even more explicitly before: turning protection off (`post /protection` — always with
a `duration` in ms), changing upstreams or `/dns_config`, access lists, TLS settings, or
anything that restarts the DNS service. After any DNS change, verify with `dig` against the
server and `get /status`.

## unbound

AdGuard forwards to an unbound container in the same stack (config `dns/unbound.conf`, with
a Redis-backed cache). There is no API for it: inspect over SSH on the DNS host from the
`dns/` directory of the checkout, e.g. `sudo docker compose logs --tail 100 unbound`.
Restarting either container interrupts LAN DNS: ask first.

## Setup (owner, once)

1. Use an AdGuard Home admin user (a dedicated one is better: add it to `users:` in
   `AdGuardHome.yaml` with a bcrypt hash; that needs a restart of AdGuard).
2. In a terminal: `.claude/lib/hl-secret set adguard-password` and type the password.
3. `ADGUARD_URL` and `ADGUARD_USER` in `homelab.local.env`.
