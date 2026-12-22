---
name: home-assistant
description: Query and control Home Assistant through its REST and WebSocket APIs - entity states, history, logbook, services, automations/scripts, device/entity/area registries, integrations, repairs, logs, backups and add-ons. Use for anything about home automation, smart devices, or the Home Assistant server.
allowed-tools: Bash("${CLAUDE_SKILL_DIR}/scripts/ha" get *), Bash("${CLAUDE_SKILL_DIR}/scripts/ha" template *), Bash("${CLAUDE_SKILL_DIR}/scripts/ha" wsget *), Bash(jq *)
---

# Home Assistant

Site specifics (install type, notable integrations, naming conventions, entities that must
never be touched) are in `${CLAUDE_SKILL_DIR}/site.local.md`. Read it first if it exists.

## Calling the API

```sh
H="${CLAUDE_SKILL_DIR}/scripts/ha"
$H get <path> [key=value ...]            # REST; /api is prepended if missing
$H post <path> --data JSON               # REST writes
$H template '<jinja>'                    # render a template on the server (read-only)
$H wsget <type> ['{"field":"value"}']    # WebSocket, read-only command types only
$H ws <type> ['{"field":"value"}']       # any WebSocket command (may change things)
```

Auth is a long-lived token for a dedicated admin user. Output is redacted: secret-named
fields, token query strings, JWTs and 64-hex tokens are masked. Do not write templates that
pull out credentials (`access_token`, `entity_picture` URLs, integration secrets).

**Stop at the first 401.** HA bans an IP after a few failed authentications (`ip_ban_enabled`),
and a ban answers 403 to everything from that machine, browser included, until the address is
removed from `/config/ip_bans.yaml` and HA restarts. Never retry with a different or test
token; report the 401 and give the setup steps.

**Keep output small.** `get /api/states` and `get /api/services` are hundreds of KB. Prefer,
in order: a single entity (`get /api/states/<entity_id>`), a server-side template, or a
registry call cut with `jq`. Templates are the cheapest way to answer most questions:

```sh
$H template '{{ states.light | selectattr("state","eq","on") | map(attribute="entity_id") | list }}'
$H template '{% for s in states.sensor if "battery" in s.entity_id and s.state|float(100) < 20 %}{{ s.entity_id }}={{ s.state }}
{% endfor %}'
$H template '{{ area_entities("Kitchen") }}'      # also: device_entities(), integration_entities(), labels()
$H template '{{ states | selectattr("state","in",["unavailable","unknown"]) | map(attribute="entity_id") | list | length }}'
```

## Common reads

| Need | Call |
|---|---|
| Up, version, location | `get /api/config` (cut with jq) |
| One entity | `get /api/states/<entity_id>` |
| History | `get /api/history/period/<ISO start> filter_entity_id=<id[,id]> end_time=<ISO> minimal_response= no_attributes=` |
| Logbook | `get /api/logbook/<ISO start> entity=<id> end_time=<ISO>` |
| Recent errors (grouped) | `wsget system_log/list` → jq `.[] | {name, level, count, message: .message[0]}` |
| Full core log | `get /api/hassio/core/logs --header 'Accept: text/plain'` (text with colour codes: `| sed 's/\x1b\[[0-9;]*m//g' | tail -n 100`) |
| Entity registry | `wsget config/entity_registry/list` → jq on `entity_id, platform, device_id, area_id, disabled_by` |
| Devices / areas / floors / labels | `wsget config/device_registry/list`, `config/area_registry/list`, `config/floor_registry/list`, `config/label_registry/list` |
| Integrations | `wsget config_entries/get` (jq `{entry_id, domain, title, state}`) |
| What uses an entity | `wsget search/related '{"item_type":"entity","item_id":"<entity_id>"}'` |
| Repairs | `wsget repairs/list_issues` |
| Automation config | `get /api/config/automation/config/<id>` (`id` is the automation's `id` attribute, not its entity_id) |
| Supervisor (HA OS) | `wsget supervisor/api '{"endpoint":"/core/info","method":"get"}'`; also `/os/info`, `/host/info`, `/addons`, `/backups`, `/resolution/info` |

## Changes

Get the owner's OK before any change, naming the entity and action. Routine device control
that the owner asked for in their message (turn a light off, set a thermostat) is that OK.

- Call a service: `$H post /api/services/<domain>/<service> --data '{"entity_id":"light.x","brightness_pct":40}'`.
  Add `return_response=` as a query parameter for services that return data.
- Automations/scripts: read the config, edit it, `post /api/config/automation/config/<id> --data @file`,
  then `post /api/services/automation/reload`. Validate first with
  `post /api/config/core/check_config` when YAML is involved.
- Registry edits (rename, area, disable): `ws config/entity_registry/update '{"entity_id":"..","name":".."}'`.
- Backups: `ws supervisor/api '{"endpoint":"/backups/new/full","method":"post","timeout":null}'`
  (slow; say so). Take one before HA updates or bulk automation edits.

Ask even more explicitly, and say what is affected, before: restarting HA core or the host,
updating core/OS/add-ons, removing integrations or devices, anything touching locks, alarms,
garage doors or cameras, and bulk edits. Never read or change users, auth providers or
tokens.

## Setup (owner, once)

1. Create a dedicated HA user for Claude (administrator, so registries and the supervisor
   API work), so its actions are attributable in the logbook. Log in as it → Profile →
   Security → Long-lived access tokens → Create.
2. In a terminal: `.claude/lib/hl-secret set ha-token` and paste it.
3. `HA_URL` in `homelab.local.env`: the LAN address (`http://<ip>:8123`), not the tunnelled
   public name.
4. WebSocket calls run `scripts/ha_ws.py` through `uv` (fetches the `websockets` package on
   first use).
