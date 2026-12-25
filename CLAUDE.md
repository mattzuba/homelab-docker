# homelab-docker

Infrastructure-as-code for Matt's homelab: one Docker Compose stack per single-purpose VM, all on
one XCP-ng host managed through Xen Orchestra (XO), plus a UniFi gateway, Home Assistant and
AdGuard Home DNS. Claude is expected to orchestrate most of the work (create VMs, write stacks,
deploy over SSH, adjust the network) and hand Matt only the steps listed under "Needs Matt".

**This repo is public on GitHub** (hosts clone it anonymously over HTTPS). Never commit secrets,
tokens, tunnel IDs, notes about security weaknesses, or site specifics (hostnames, IPs, domain,
usernames, object IDs). Those live in git-ignored files:

| File | Holds | Loaded |
|---|---|---|
| `CLAUDE.local.md` | Domain, networks, machine table, SSH details, per-host notes | Always, with this file |
| `homelab.local.env` | URLs and usernames for the API wrappers (template: `homelab.env.example`) | By the wrappers |
| `.claude/skills/<skill>/site.local.md` | IDs and notes for one system | When that skill runs |
| Desktop keyring (`.claude/lib/hl-secret`) | API tokens and passwords | By the wrappers, never shown |

If `CLAUDE.local.md` is missing (fresh clone, or a worktree Claude Code didn't make:
`.worktreeinclude` copies these files into its own), say so before acting on anything
host-specific. Volatile facts carry an "as of" date; re-check them live instead of trusting
the file.

## Ground rules

- **Ask before anything disruptive**: deleting, hard-stopping or rebooting a VM, reverting a
  snapshot, any pool/host action, `docker compose down`, removing volumes, restarting the
  gateway or DNS, editing networks/VLANs/firewall. Each skill lists its disruptive calls.
- **Extra care on shared dependencies**: `dns` is the LAN's only resolver, `xo` is what the XO
  API is served from (rebooting it cuts the tools off), `pocketid` is SSO for other apps,
  `vaultwarden` is the password manager, the UniFi gateway carries everything.
- **Secrets**: never print `.env` contents, tokens or tunnel credentials. Generate secrets on the
  server (`openssl rand -hex 32`), copy files host-to-host without displaying them, and mask when
  inspecting (watch for `KEY: value` lines as well as `KEY=value`). Permission to reuse a token
  for one thing does not carry over to the next. Never ask Matt to paste a credential into
  chat: he stores it with `.claude/lib/hl-secret set <key>` in a terminal.
- **Git**: your changes go through Forgejo with the `forgejo` skill: an issue Matt approved
  (`agent/ready`), branch `agent/<name>` from an up-to-date `master`, a Forgejo PR to `origin`, and
  Matt's `promote/*` label, which makes the bridge open the GitHub PR (`agents/README.md`). An
  approved issue covers committing, pushing its branch and opening its PR; without one, commit and
  push only when asked. Matt merges on GitHub and the bridge brings `master` back to Forgejo
  within minutes. GitHub is the source of truth: never push to Forgejo's `master`, and push
  straight to GitHub's `master` only when Matt asks for that (Matt may push there directly at any
  time). Message style `[service] short lowercase summary` (e.g. `[rivianmate] add RivianMate`).
  Commits become public, author email included, so don't use an address on the homelab's domain.
- Before building a new service, read the most recent comparable directory (`forgejo/`,
  `rivianmate/`) and mirror it.

## Tools: skills over MCP

Each system has a skill under `.claude/skills/` that wraps its API in a small `curl` script
(output is compact JSON with secrets redacted; read-only calls are pre-approved, writes
prompt). Load the skill for the system at hand:

| Skill | System | API |
|---|---|---|
| `xcp-ng` | Hypervisor: VMs, storage, snapshots, backups, VM creation; host diagnostics and low-level settings | XO REST v0; `xe` over SSH as fallback |
| `unifi` | Gateway, switches, APs, clients, VLANs, DHCP reservations, firewall, local DNS | UniFi Network (official + internal) |
| `home-assistant` | Entities, automations, registries, integrations, HA OS supervisor | HA REST + WebSocket |
| `adguard` | DNS filtering, query log, rewrites, clients; unbound behind it | AdGuard Home `/control` |
| `cloudflare` | Public DNS records, tunnels and their health, Access apps; stale-record cleanup | Cloudflare API v4 |
| `forgejo` | Issues, PRs, checks and job logs in any repo behind Forgejo; converting a repo to that workflow | Forgejo API v1 |

`.claude/lib/hl-secret status` shows which credentials are stored. If a wrapper reports a
missing secret or setting, give Matt that skill's "Setup" steps.

## Infrastructure

A single XCP-ng host runs every VM; XO itself is a VM on it. Disk is the tight resource:
check free space on the SR before every new VM. Networks, machines and addresses are in
`CLAUDE.local.md`. VMs take their address by DHCP from the UniFi gateway; ask Matt which
network a new VM belongs on.

VM name in XO = machine hostname = public FQDN (`<service>.<domain>`). SSH uses a
`<service>-internal.<domain>` name where one exists, because public names of tunnelled services
resolve to Cloudflare. **New hosts use `/opt/homelab`**; older hosts were cloned to
`/opt/homelab-docker` and stay there (the machine table says which).

## SSH

Connection details (user, key, exceptions) are in `CLAUDE.local.md`. The local shell is zsh,
which does not word-split variables: wrap repeated SSH options in a function rather than a
variable. Use `-o BatchMode=yes -o ConnectTimeout=6` when looping over hosts.

## Host baseline (`user-data.yaml`)

Every VM is AL2023 built from `user-data.yaml`, which is the source of truth for host config.
It sets up: the admin user with Matt's key, Docker CE + compose plugin, XCP-ng guest tools,
kernel 6.12 with live patching, acme.sh under `/root/.acme.sh`, Docker `live-restore`, a 500M
journal cap, dnf's cache in RAM (`var-cache-dnf.mount`; written to disk it was about half of each
VM's nightly backup), then disables cloud-init and reboots.

- **Patching is automatic**: `dnf-upgrade.timer` runs nightly and calls
  `/usr/local/bin/check-reboot-livepatch.sh`, which restarts stale services, verifies them and
  can reboot the VM by itself when the kernel's live-patch window expires.
  `maintenance-reboot.timer` (Sun 03:30) reboots only when needed; `docker-prune.timer`
  (Sun 04:30) clears old images. An unexplained reboot is usually one of these: check
  `journalctl -t update-script -t maintenance-reboot`.
- Those scripts are embedded in `user-data.yaml` and were also copied to every existing host. A
  change there must be rolled out to the running hosts as well as committed.
- cloud-init pitfalls already hit: one unavailable package in `packages:` makes it install none
  of them (that is why `kernel6.12` is installed in `runcmd` with `--releasever=latest`), and
  live patching must be enabled before the kernel is installed.
- Optional ntfy alerts from the post-upgrade script read `/etc/homelab/notify.env` (0600).
- XO's web UI keeps a copy of `user-data.yaml` as a stored cloud-config template. When the
  file changes, push it there with the `xcp-ng` skill's `xo-cloud-config push` (the repo
  file is the source; never edit the XO copy by hand).

## Service conventions

Each service directory holds `compose.yml` (older ones use `compose.yaml`), `.env.example`,
`README.md`, and `cloudflared.example.yaml` when it is tunnelled. Git ignores `.env`,
`cloudflared.yaml` and `compose.override.yaml`.

- `include:` `../common/watchtower/compose.yaml`, plus `../common/cloudflare/compose.yaml` for
  tunnelled services. On the host, sparse-checkout is `common <service>`.
- `.env` always has `COMPOSE_REMOVE_ORPHANS=true`, `HOSTNAME=<fqdn>`, and for tunnels
  `CF_TUNNEL_NAME` and `CF_TUNNEL_HOST`. `TZ=America/Phoenix`.
- Every container carries `com.centurylinklabs.watchtower.scope=${HOSTNAME}` and
  `restart: unless-stopped`. Images track `:latest` (or a major tag for databases) and Watchtower
  updates them daily at 08:00, so flag any upstream that needs a backup before upgrading or has
  one-way migrations.
- Publish no host ports for tunnelled apps: cloudflared reaches the app by service name on the
  default network. Put databases on an `internal: true` network. Set
  `no-new-privileges:true`; add `read_only`/`cap_drop`/fixed UIDs only when the image is known
  to tolerate them.
- Require secrets with `${VAR:?message}`, build connection strings in compose from a hex
  password, and never keep an upstream default password.
- **Auth**: Pocket ID is the OIDC provider. Apps without OIDC go behind a Cloudflare Access
  application that uses Pocket ID as its identity provider, set up before the app is first
  exposed.
- **Notifications**: ntfy (deny-all by default, token auth). Watchtower reads its ntfy URL from
  `common/watchtower/.env`, which is not in git: copy it from an existing host without printing
  it. ntfy sits behind Cloudflare, which answers the default User-Agent of Python's urllib with
  403 (error 1010): set a User-Agent in any script that posts to it. Never print a response
  body from ntfy's `/v1/account`; it lists the account's tokens. Apps that cannot post to ntfy
  use an Apprise API sidecar (see `rivianmate/`). Prefer a new write-only ntfy user and token
  per app.
- **LAN-only TLS** (`xo`, `dns`): acme.sh on the host with the Cloudflare DNS challenge and the
  `docker` deploy hook; see those READMEs.
- Validate locally before committing: `docker compose config` with a throwaway `.env`, then
  delete it.

## Deploying a new service

Claude does:
1. Research upstream's deployment docs, write the service directory, validate, and (when asked)
   open the PR. Hosts clone from GitHub, so step 3 needs it merged there.
2. Create the VM and verify the baseline (`xcp-ng` skill, "Creating a VM").
3. On the VM:
   ```sh
   sudo git clone --no-checkout https://github.com/mattzuba/homelab-docker /opt/homelab
   sudo git -C /opt/homelab sparse-checkout set common <service>
   sudo git -C /opt/homelab checkout master
   ```
4. Create `<service>/.env` from the example with generated secrets, `cloudflared.yaml` from its
   example, and copy `common/watchtower/.env` from an existing host. All `.env` files are
   `root:root` mode `0600`.
5. `sudo docker compose config`, pull images, start only the app and its dependencies (not
   cloudflared), and smoke-test from inside the Docker network. Nothing is reachable from
   outside at this point.
6. With Matt's OK: on the VM's UniFi client entry, a DHCP reservation for its current address
   and the local DNS record `<service>-internal.<domain>` (`unifi` skill).
7. Report what is running and list Matt's remaining steps with exact commands.

Needs Matt (no tooling for these in a Claude session):
- Cloudflare tunnel: `sudo docker compose run --rm cloudflared-login` (browser approval), then
  `cloudflared-create` (put the tunnel ID in `cloudflared.yaml`, two places) and
  `cloudflared-route`. Then `sudo docker compose up -d`.
- Cloudflare Access applications, Pocket ID OIDC clients, and any first-run wizard or
  third-party sign-in in the app.
- Creating API tokens and storing them with `.claude/lib/hl-secret set`.

## Working on existing hosts

- Checkouts are root-owned: use `sudo git -C <checkout> ...`.
- Most checkouts are well behind `master`, and some hosts have uncommitted local edits
  (`CLAUDE.local.md` says which). Look at `git status` and `git diff` before pulling, and bring
  local edits back into the repo rather than overwriting them.
- After a pull: `sudo docker compose up -d` in the service directory, then check
  `sudo docker compose ps` for health.
- Tearing down a tunnelled service leaves its public DNS records (and sometimes the tunnel and
  an Access app) behind: run the `cloudflare` skill's `cf tunnel-dns` afterwards and offer to
  remove what it flags.
- Run compose commands from the service directory; the included common files resolve `.env` and
  `cloudflared.yaml` relative to it.
