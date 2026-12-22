---
name: unifi
description: Query and manage the UniFi gateway and Network application over its local API - clients, devices, networks/VLANs, WiFi, DHCP reservations, port forwards, firewall and traffic rules, local DNS records, health and events. Use for anything about the router, switches, APs, connected clients or LAN/VLAN configuration.
allowed-tools: Bash("${CLAUDE_SKILL_DIR}/scripts/unifi" get *), Bash(jq *)
---

# UniFi gateway and Network app

Site specifics (console name, site ID for the official API, which networks/VLANs exist and
what lives on each) are in `${CLAUDE_SKILL_DIR}/site.local.md`. Read it first. If it is
missing, build it from `int/sites`, `site/rest/networkconf` and `site/rest/wlanconf` and offer
to save it (it is git-ignored).

## Calling the API

```sh
"${CLAUDE_SKILL_DIR}/scripts/unifi" <get|post|put|delete> <path> [key=value ...] [--data JSON]
```

Path shortcuts:

| Prefix | Expands to | API |
|---|---|---|
| `int/` | `/proxy/network/integration/v1/` | Official, documented, stable. IDs are UUIDs; needs the site UUID. |
| `site/` | `/proxy/network/api/s/<site>/` | Classic internal API. Everything the UI can do; replies are `{"meta":{"rc":"ok"},"data":[...]}`. |
| `v2/` | `/proxy/network/v2/api/site/<site>/` | Newer internal API (traffic rules, firewall policies, static DNS, active clients). |

Auth is an `X-API-KEY` header. Responses are redacted: UniFi prefixes secret fields with
`x_` (WiFi passphrases, RADIUS secrets, SSH passwords) and those come back as `<redacted>`.
Never try to read them another way.

Prefer the official API when it covers the task; use the internal ones for the rest. Internal
replies are large: always pipe through `jq` and pick fields, e.g.
`... get site/stat/sta | jq -c '.data[] | {hostname, name, ip, mac, network, essid, uptime}'`.

## Common reads

`<siteId>` is the site UUID in `site.local.md` (or `get int/sites`). Official list calls are
paged (`offset`, `limit` ≤200, reply has `totalCount`) and return small objects; prefer them.

| Need | Call |
|---|---|
| App version | `get int/info` |
| Devices | `get int/sites/<siteId>/devices limit=200` ; `.../devices/<id>` ; `.../devices/<id>/statistics/latest` |
| Clients (no IPs) | `get int/sites/<siteId>/clients limit=200` |
| Clients with IPs | `get v2/clients/active` (large: jq `{name, hostname, ip, mac, network_name, last_uplink_name}`) or `get site/stat/sta` |
| Networks / VLANs | `get int/sites/<siteId>/networks` ; DHCP and subnet detail: `get site/rest/networkconf` |
| WiFi | `get int/sites/<siteId>/wifi/broadcasts` |
| Firewall | `get int/sites/<siteId>/firewall/zones` ; `.../firewall/policies limit=200` (≈140 policies: jq by name/zone) |
| ACL rules, traffic lists | `get int/sites/<siteId>/acl-rules` ; `.../traffic-matching-lists` |
| Local DNS records | `get int/sites/<siteId>/dns/policies` (same records as `v2/static-dns`) |
| WANs, VPN, RADIUS | `get int/sites/<siteId>/wans` ; `.../vpn/servers` ; `.../radius/profiles` |
| Health summary | `get site/stat/health` (WAN, LAN, WLAN subsystems) |
| Gateway / system | `get site/stat/sysinfo` |
| Known clients, reservations, host names | `get site/rest/user` (≈120 KB: jq `{_id, name, mac, use_fixedip, fixed_ip, local_dns_record}`) |
| Port forwards | `get site/rest/portforward` |
| Static routes | `get site/rest/routing` |

Endpoint sets differ between Network app versions (this list was checked on 11.1). If a path
404s, check `int/info` for the version and look for the equivalent rather than guessing
repeatedly; the Network app's Settings → Control Plane → Integrations page links the official
API reference for the installed version.

## Changes

Each needs the owner's OK before you send it, with the exact object and fields you will
change. Read the object first and send back only what changes.

- **DHCP reservation**: `put site/rest/user/<_id> --data '{"use_fixedip":true,"network_id":"<id>","fixed_ip":"<ip>"}'`.
  A client not yet known is created with `post site/rest/user --data '{"mac":"..","name":"..",...}'`.
  The lease only changes on the client's next renewal.
- **Host name for a client**: on the same entry, `put site/rest/user/<_id> --data '{"local_dns_record":"<fqdn>","local_dns_record_enabled":true}'`.
  The gateway answers it for the whole LAN. Prefer this to a DNS policy when the name belongs to one client.
- **Name a client**: `put site/rest/user/<_id> --data '{"name":"..."}'`.
- **Local DNS record not tied to a client**: `post int/sites/<siteId>/dns/policies --data '{"type":"A_RECORD","domain":"<fqdn>","ipv4Address":"<ip>","enabled":true,"ttlSeconds":0}'`
  (shape as returned by the read; check an existing record first).
- **Restart a device**: `post int/sites/<siteId>/devices/<id>/actions --data '{"action":"RESTART"}'`.
  **PoE power-cycle a port**: `post int/sites/<siteId>/devices/<id>/interfaces/ports/<idx>/actions --data '{"action":"POWER_CYCLE"}'`.
- **Block / kick a client**: `post site/cmd/stamgr --data '{"cmd":"block-sta","mac":".."}'` (`unblock-sta`, `kick-sta`).

Disruptive, ask even more explicitly and say what drops: restarting the gateway (the whole
LAN and internet go down), editing networks/VLANs, WiFi, firewall policies or port forwards,
provisioning or adopting devices, firmware upgrades. Never change WAN settings, admin
accounts, or remote access from here.

## Setup (owner, once)

1. UniFi Network → Settings → Control Plane → Integrations → Create API Key. The key acts
   with the rights of the admin who creates it; a separate limited admin keeps it scoped.
2. In a terminal: `.claude/lib/hl-secret set unifi-api-key` and paste it.
3. `UNIFI_URL` (the console's HTTPS name, matching its certificate) and `UNIFI_SITE`
   (internal site name, usually `default`) in `homelab.local.env`.
