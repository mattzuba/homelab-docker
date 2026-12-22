# xe and dom0 over SSH

Read this only when XO cannot do the job: XO is down, the setting is below what XO's REST API
exposes, or you need host diagnostics. XO and `xe` act on the same XAPI database, so changes
made either way show up in both.

```sh
X="${CLAUDE_SKILL_DIR}/scripts/xe"
$X get <xe-command> [param=value ...]   # read-only by name (*-list, *-param-get, *-param-list, *-data-source-*)
$X run <xe-command> [param=value ...]   # any xe command
$X diag <name> [lines]                  # fixed read-only checks; `$X diag` lists them
$X host '<shell command>'               # anything else on dom0
```

The host is `XCP_HOST` in `homelab.local.env`, reached as root with SSH keys (no secret in the
keyring). Arguments are quoted for the remote shell, so `name-label='a b'` works as typed.

**This is a root shell on the hypervisor.** Everything except `get` and `diag` needs the
owner's OK first, naming the exact command. Never: install, remove or update packages on dom0
(patching goes through XO's rolling update), edit files under `/etc`, change PIFs,
bonds or the management interface (that can cut the host off the network), restart the
toolstack while a task is running, or reboot or shut down the host. `secret-*` commands are
refused by the wrapper.

## Reading

Always pass `params=` (or `param-name=`); `*-param-list` dumps hundreds of lines.
`--minimal` gives comma-separated values only.

| Need | Command |
|---|---|
| VMs | `get vm-list is-control-domain=false params=uuid,name-label,power-state` |
| One VM parameter | `get vm-param-get uuid=<uuid> param-name=platform` (also `other-config`, `HVM-boot-params`, `VCPUs-max`, `memory-static-max`) |
| A VM's disks / NICs | `get vbd-list vm-uuid=<uuid> params=device,vdi-name-label,type` ; `get vif-list vm-uuid=<uuid> params=device,network-name-label,MAC` |
| SR use | `get sr-list params=uuid,name-label,physical-size,physical-utilisation,virtual-allocation` |
| VDIs on an SR | `get vdi-list sr-uuid=<uuid> params=uuid,name-label,virtual-size,physical-utilisation,is-a-snapshot` |
| Networks, PIFs, VLANs | `get network-list params=uuid,name-label,bridge` ; `get pif-list params=device,VLAN,IP,currently-attached` |
| PCI / USB devices | `get pci-list` ; `get pusb-list params=uuid,description,passthrough-enabled` |
| Running tasks | `get task-list params=uuid,name-label,status,progress` |
| Host metrics | `get host-data-source-list host=<name>` then `get host-data-source-query host=<name> data-source=<name>` |

Diagnostics (`$X diag <name>`):

| Name | Shows |
|---|---|
| `disk` | dom0 root, `/var/log`, and the SR's real filesystem use (thin SR, so this is the truth) |
| `load` | uptime, Xen free memory, one `xentop` sample per domain |
| `failed` | failed systemd units, host enabled and free memory |
| `xapi-errors [n]` | last n error lines from `/var/log/xensource.log` |
| `smlog [n]` | last n lines of the storage manager log (snapshot, coalesce, VDI errors) |
| `dmesg [n]` | kernel warnings and errors |
| `smart` | NVMe/SATA health, wear and error counters |
| `patches [n]` | pending dom0 updates (reads only; install through XO) |

## Changing (each with the owner's OK)

- VM setting XO lacks: `run vm-param-set uuid=<uuid> platform:exp-nested-hvm=true` (nested
  virtualization, experimental), `other-config:...`, start order
  `order=<n> start-delay=<s>`. Most platform changes apply on the next VM boot.
- Remove a key: `run vm-param-remove uuid=<uuid> param-name=platform param-key=<key>`.
- Insert / eject ISO: `run vm-cd-insert vm=<name> cd-name=<iso>` ; `run vm-cd-eject vm=<name>`.
- Rescan an SR: `run sr-scan uuid=<sr uuid>`.
- Stuck task: `run task-cancel uuid=<uuid>`.
- PCI passthrough: `run vm-param-set uuid=<uuid> other-config:pci=0/0000:<bdf>`, with the VM
  halted (and the device hidden from dom0 first, which needs a host reboot: ask).
- XO down, recovery: `run vm-start vm=xo.<domain>` or check `get vm-list name-label=xo.<domain> params=power-state`;
  `xe-toolstack-restart` via `host` only if XAPI itself is wedged (VMs keep running; tasks are lost).
