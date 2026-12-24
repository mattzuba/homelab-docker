---
name: cloudflare
description: Query and manage Cloudflare for the homelab's public zone - DNS records, Cloudflare Tunnels and their connectors, Access applications. Use for public DNS, tunnel routes and health, cleaning up stale DNS records after a tunnel or service is torn down, or anything else in the Cloudflare dashboard.
allowed-tools: Bash("${CLAUDE_SKILL_DIR}/scripts/cf" get *), Bash("${CLAUDE_SKILL_DIR}/scripts/cf" tunnel-dns), Bash("${CLAUDE_SKILL_DIR}/scripts/cf" ids), Bash(jq *)
---

# Cloudflare (DNS, Tunnels, Access)

Site specifics (zone, which tunnels serve which hosts, names that live elsewhere) are in
`${CLAUDE_SKILL_DIR}/site.local.md`. Read it first. If it is missing, build it from
`cf tunnel-dns` and offer to save it (it is git-ignored).

## Calling the API

```sh
"${CLAUDE_SKILL_DIR}/scripts/cf" <get|post|put|patch|delete> <path> [key=value ...] [--data JSON]
"${CLAUDE_SKILL_DIR}/scripts/cf" tunnel-dns     # stale-record report, read-only
"${CLAUDE_SKILL_DIR}/scripts/cf" ids            # zone and account IDs in use
```

| Prefix | Expands to |
|---|---|
| `zone/` | `/zones/<zone id>/` (the zone named by `CF_ZONE`) |
| `acct/` | `/accounts/<account id>/` (the account that owns the zone) |

Auth is a scoped API token (Bearer). Replies are `{"success":..,"result":..,"result_info":..}`:
pipe through `jq '.result'`. Lists are paged (`per_page` ≤100 is safe, `page`, and
`result_info.total_pages`). Secret-looking fields are redacted (tunnel secrets, IdP client
secrets). The wrapper refuses calls whose reply is itself a credential (tunnel tokens,
creating or rolling API tokens) and `--raw`.

## Common reads

| Need | Call |
|---|---|
| DNS records | `get zone/dns_records per_page=100` ; one name: `get zone/dns_records name=<fqdn>` ; by type: `type=CNAME` |
| Tunnels | `get acct/cfd_tunnel is_deleted=false` (`status`: healthy, degraded, down, inactive = never ran) |
| A tunnel's connectors | `get acct/cfd_tunnel/<id>/connections` (host, version, origin IP, colo) |
| Tunnel ingress (remotely managed tunnels only) | `get acct/cfd_tunnel/<id>/configurations`; locally managed ones keep it in the host's `cloudflared.yaml` |
| Access apps, policies, IdPs | `get acct/access/apps` ; `.../access/apps/<id>/policies` ; `get acct/access/identity_providers` |
| Zone settings | `get zone/settings/ssl` ; `get zone/settings` (all) |
| Token check | `get /user/tokens/verify` (user token) or `get acct/tokens/verify` (account token) |

## Stale DNS after a tunnel is torn down

A tunnel route is a proxied CNAME `<host>` → `<tunnel id>.cfargotunnel.com`. Deleting the
tunnel (`cloudflared-delete`, or retiring the VM) leaves the record behind, serving a Cloudflare
error page (HTTP 530) to anyone who visits.

1. `cf tunnel-dns` returns three lists:
   - `records`: every tunnel CNAME with its tunnel, the Access apps on that hostname
     (`access_apps`) and a `verdict`. `stale: no such tunnel`
     and `stale: tunnel deleted` are safe to remove; `check: ...` means the tunnel exists
     but is down or never ran (the host may just be off: check the VM in XO, then ask).
   - `tunnels_without_dns`: live tunnels that no record points at (leftovers to delete, or
     routes in another zone).
   - `access_apps_without_dns`: Access applications for hostnames with no record at all
     (apps on a stale record are listed with that record instead).
2. Show the owner the stale names and record IDs and get an OK for that list.
3. `cf delete zone/dns_records/<record_id>` for each, then run `cf tunnel-dns` again.
4. Offer to remove the leftover tunnel (see below) and Access apps
   (`cf delete acct/access/apps/<id>`, needs Access edit permission).

## Changes

Each needs the owner's OK, with the exact record or object and fields. Read it first.

- **Tunnel route** (what `cloudflared-route` does): `post zone/dns_records --data '{"type":"CNAME","name":"<fqdn>","content":"<tunnel id>.cfargotunnel.com","proxied":true}'`.
- **Edit a record**: `patch zone/dns_records/<id> --data '{...changed fields...}'`.
- **Delete a record**: `delete zone/dns_records/<id>`.
- **Delete a tunnel**: stop its cloudflared first, then `delete acct/cfd_tunnel/<id>/connections`
  and `delete acct/cfd_tunnel/<id>`. The host's credentials file for it becomes useless.

Disruptive, ask even more explicitly and say what breaks: deleting or repointing a record
that is in use, deleting a tunnel with active connectors, Access application or policy changes
(they gate who can reach an app). Never change nameservers, DNSSEC, the zone's SSL/TLS mode,
mail records (MX, SPF, DKIM, DMARC) or account members from here unless the owner asks for
that specific change, and never fetch a tunnel token.

## Setup (owner, once)

1. Cloudflare dashboard → My Profile → API Tokens → Create Token → Custom token:
   - Zone · Zone · Read, Zone · DNS · Edit; Zone Resources: Include · Specific zone · the zone.
   - Account · Cloudflare Tunnel · Edit (Read if tunnels should only be inspected).
   - Account · Access: Apps and Policies · Read (Edit to let Claude remove stale apps).
2. In a terminal: `.claude/lib/hl-secret set cloudflare-api-token` and paste it.
3. `CF_ZONE=<zone name>` in `homelab.local.env`. Optionally run `cf ids` and add the
   `CF_ZONE_ID` and `CF_ACCOUNT_ID` it prints, which saves a lookup on every call.
