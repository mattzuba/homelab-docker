---
name: xcp-ng
description: Manage the XCP-ng hypervisor through the Xen Orchestra REST API, and directly with xe over SSH - list/inspect VMs, hosts, storage, networks, snapshots, backups and tasks; create, start, stop or snapshot VMs; low-level VM settings (nested virtualization, passthrough) and host diagnostics (disk, logs, SMART); keep XO's stored cloud-config template in step with user-data.yaml. Use for any VM lifecycle, capacity, backup or hypervisor health question.
allowed-tools: Bash("${CLAUDE_SKILL_DIR}/scripts/xo" get *), Bash("${CLAUDE_SKILL_DIR}/scripts/xe" get *), Bash("${CLAUDE_SKILL_DIR}/scripts/xe" diag *), Bash("${CLAUDE_SKILL_DIR}/scripts/xo-cloud-config" list), Bash("${CLAUDE_SKILL_DIR}/scripts/xo-cloud-config" diff *), Bash(jq *)
---

# XCP-ng via Xen Orchestra REST (and xe)

Two paths to the same hypervisor:
- **XO REST** (`scripts/xo`, below): the default. It does VM creation with cloud-init,
  backups, alarms, stats history and patching, and it is the narrower credential.
- **xe over SSH** (`scripts/xe`, a root shell on the host): when XO is down, for settings XO's
  API does not expose (platform flags such as nested virtualization, start order, passthrough,
  ISO insert), and for host diagnostics (real SR use, XAPI/SM logs, SMART, `xentop`). Read
  `${CLAUDE_SKILL_DIR}/xe.md` before using it.

For "how much disk is really left", `scripts/xe diag disk` is the truth on a thin SR.

Site specifics (pool, host, SR, template and network IDs; host notes) are in
`${CLAUDE_SKILL_DIR}/site.local.md`. Read it before any call that needs an ID. If it is
missing, look the IDs up with the calls below and offer to write it (it is git-ignored).

## Calling the API

```sh
"${CLAUDE_SKILL_DIR}/scripts/xo" <get|post|put|patch|delete> <path> [key=value ...] [--data JSON|@file|-]
```

Base is `$XO_URL/rest/v0`. Output is compact JSON with secrets redacted. Errors print
`HTTP <code>` to stderr and exit 22. If it says a secret or setting is missing, stop and
give the owner the fix from the "Setup" section; never ask for the token in chat.

Query parameters on collections:
- `fields=id,name_label,power_state` — without `fields` a collection returns only hrefs. `*` for all.
- `filter=` uses XO's syntax: `power_state:Running`, `name_label:rivian`, `$VM:<uuid>`,
  `!isDefaultTemplate?` (but `isDefaultTemplate?:false` is a parse error).
- `limit=N`. `markdown=true` returns a markdown table (smallest output for a quick look).

Cut output with `jq` rather than asking for `*`.

## Common reads

| Need | Call |
|---|---|
| VM list | `get /vms fields=id,name_label,name_description,power_state,mainIpAddress,CPUs,memory` |
| One VM | `get /vms/<id> fields=...` ; disks `get /vms/<id>/vdis` ; stats `get /vms/<id>/stats` |
| VM's NICs | `get /vifs fields=id,device,MAC,\$network filter='$VM:<vm id>'` |
| Host memory | `get /hosts fields=name_label,memory,power_state` |
| SR free space | `get /srs/<sr id> fields=name_label,size,physical_usage,usage` (bytes; free = size - physical_usage) |
| Networks | `get /networks fields=id,name_label,nbd` |
| Templates | `get /vm-templates fields=id,name_label filter='!isDefaultTemplate?'` |
| Snapshots | `get /vm-snapshots fields=id,name_label,snapshot_time,\$snapshot_of` |
| Alarms / messages | `get /alarms fields=*` ; `get /hosts/<id>/missing_patches` |
| Backups | `get /backup-jobs fields=name,mode,type,settings,vms` ; logs come oldest first, so `get /backup-logs fields=id,status,start,end,jobId filter=jobId:<job id>` then jq `sort_by(.start) | .[-5:]` |
| A task | `get /tasks/<id> wait=result` |

A VM is backed up only if a backup job's VM selection covers it: check jobs and recent logs
before saying it is.

## Actions

Actions are `post /<collection>/<id>/actions/<name>`. Add `sync=true` to wait for the
result; otherwise the reply is `{"taskId": ...}` to poll with `get /tasks/<id> wait=result`.

- Start: `post /vms/<id>/actions/start sync=true`
- Clean shutdown / reboot: `actions/clean_shutdown`, `actions/clean_reboot`
- Snapshot: `post /vms/<id>/actions/snapshot sync=true --data '{"name_label":"before <change>"}'`
- Delete a VIF: `delete /vifs/<id>`

**Ask the owner first** for anything disruptive: shutdown, reboot, hard_* actions, revert,
delete of any object, migrate, any host or pool action. There is no confirm-token step in
the REST API; the permission prompt and your question are the only guard. Take a snapshot
before risky changes to an existing VM and say so. Shared dependencies (DNS, the XO VM, SSO,
the password manager) are named in `CLAUDE.local.md`; rebooting the XO VM cuts this API off.

## Creating a VM

Defaults match the fleet: the AL2023 template, 2 vCPU, 2 GiB RAM, the template's disk (the
root filesystem grows on first boot), UEFI, auto power-on.

1. Agree on the name (`<service>.<domain>`), the network, and any non-default sizing.
2. Capacity: SR free space and host memory (table above). Disk is the tight resource.
3. Build the cloud-config: `user-data.yaml` with `hostname: {name}` replaced by the FQDN.
   Only XO's web UI fills `{name}` (from the VM name, in the browser before it sends the
   request); `create_vm` writes `cloud_config` to the config drive unchanged, and the drive's
   meta-data carries no hostname, so an unfilled placeholder would become the hostname. Write the body to the scratchpad:
   ```sh
   jq -n --rawfile cc <filled user-data> --arg name <fqdn> --arg desc "<Human name>" \
     --arg tpl <template id> --arg net <network id> \
     '{name_label:$name, name_description:$desc, template:$tpl, cpus:2, memory:2147483648,
       autoPoweron:true, vifs:[{device:"0", network:$net}], cloud_config:$cc,
       destroy_cloud_config_vdi:true, boot:true}' > body.json
   ```
   - `device:"0"` replaces the template's VIF. Without `device`, the VIF is added next to it and
     the VM gets two.
   - `destroy_cloud_config_vdi:true` makes XO unplug and delete the `XO CloudConfigDrive` disk
     shortly after the first boot (cloud-init has read it by then, and is disabled after its
     run). XO ignores it without `boot:true`, so a VM created with `boot:false` keeps the disk.
4. `post /pools/<pool id>/actions/create_vm sync=true --data @body.json` → new VM id. This also
   starts the VM.
5. Check that it has one VIF, on the right network (`get /vifs ... filter='$VM:<id>'`).
6. cloud-init installs everything and reboots once (about four minutes). Poll
   `get /vms/<id> fields=mainIpAddress,power_state` until an address appears, then SSH in.
7. Verify the build: `cloud-init status --long` reports disabled and
   `/etc/cloud/cloud-init.disabled` exists, `docker --version` works, `uname -r` is 6.12,
   `systemctl --failed` is empty, and the `dnf-upgrade`, `maintenance-reboot` and
   `docker-prune` timers are enabled. `get /vms/<id>/vdis` lists only the system disk; if the
   config drive is still there after 10 minutes, XO's removal failed: tell the owner and offer
   to delete it.
8. Tell the owner the VM is not in a backup job yet.

## Cloud-config template (XO web UI copy of `user-data.yaml`)

XO's web UI keeps stored cloud-config templates; one of them (named in `site.local.md`) is a
copy of the repo's `user-data.yaml`, used when a VM is made by hand. The repo file is the
source: VM creation above reads the file, and the XO copy is only kept in step with it. These
templates are not in the REST API, so this script uses XO's JSON-RPC API (WebSocket, same
token; needs Node 22+):

```sh
"${CLAUDE_SKILL_DIR}/scripts/xo-cloud-config" list                 # names, ids, sizes
"${CLAUDE_SKILL_DIR}/scripts/xo-cloud-config" diff <name> [file]   # exit 1 + diff if they differ
"${CLAUDE_SKILL_DIR}/scripts/xo-cloud-config" push <name> [file]   # replace it with the file
```

`[file]` defaults to the repo's `user-data.yaml`. `push` writes nothing when they already
match, reads the template back afterwards, and fails if it differs; `--create` before the name
adds a missing template. Whenever `user-data.yaml` changes (with its rollout to running hosts),
`diff` and then `push`. `push` changes XO, so say what you are pushing; it replaces the stored
text and keeps no history, so if `diff` shows edits that are not in the repo, bring them back
into `user-data.yaml` (or ask) before pushing over them.

If a body field or path is unclear, the schema is public:
`curl -s $XO_URL/rest/v0/docs/swagger.json | jq '.paths["/vms/{id}/actions/migrate"]'`
(read `XO_URL` from `homelab.local.env`; no auth needed).

## Setup (owner, once)

1. XO web UI → user menu → Settings / Authentication tokens → create a token.
2. In a terminal: `.claude/lib/hl-secret set xo-token` and paste it.
3. `XO_URL` in `homelab.local.env`.
