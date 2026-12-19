## Intro

This is a Docker Compose setup for [Forgejo](https://forgejo.org/) with a locally configured Cloudflared tunnel that carries both the web UI (HTTPS) and git over SSH. Also includes Watchtower.

The stack is Forgejo (rootless image, LTS major 15) and Postgres 18. Nothing is published on the host: cloudflared reaches the web UI at `forgejo:3000` and Forgejo's built-in SSH server at `forgejo:2222` over the Docker network. Each needs its own public hostname, because a tunnel hostname maps to one service:

| Hostname | Tunnel service | Used for |
|---|---|---|
| `forgejo.your.tld` (`HOSTNAME`) | `http://forgejo:3000` | Web UI, API, git over HTTPS, LFS |
| `forgejo-ssh.your.tld` (`FORGEJO_SSH_HOST`) | `ssh://forgejo:2222` | git over SSH, via `cloudflared access ssh` on the client |

Sign-in is Pocket ID only. Local sign-up and the username/password sign-in form are both off, account passwords are refused over HTTP Basic, and accounts are created on a user's first OIDC sign-in. Git over HTTPS and the API take a personal access token (Settings > Applications) as the password. Nothing is visible without signing in, and new repos are private by default (see `compose.yml` to change either).

## Prereqs

* Cloudflare account
* Pocket ID, for the OIDC client
* `cloudflared` installed on each machine that will use git over SSH

## Instructions

1. Clone the repo
2. Copy .env.example to .env and fill it in (hostnames, `FORGEJO_SECRET_KEY`, `POSTGRES_PASSWORD`)
3. Copy cloudflared.example.yaml to cloudflared.yaml and set both hostnames (no need to set the tunnel ID yet, we'll get there)
4. Run `docker compose run --rm cloudflared-login` and follow the instructions
5. Run `docker compose run --rm cloudflared-create`. Note the tunnel id displayed in the output and then modify your cloudflared.yaml file appropriately
6. Run `docker compose run --rm cloudflared-route` to create the DNS route for the web hostname, then route the SSH hostname to the same tunnel:
   `docker compose run --rm cloudflared-tunnel tunnel route dns --overwrite-dns forgejo forgejo-ssh.your.tld`
7. Run `docker compose up -d`. The web installer is skipped: `.env` supplies the secret key and the database, and Forgejo generates its other secrets into `app.ini` on first start
8. Set up Pocket ID sign-in (below). Until then nobody can sign in

### Pocket ID sign-in

1. In Pocket ID, create an OIDC client named Forgejo with callback URL `https://forgejo.your.tld/user/oauth2/pocketid/callback`, and allow only the groups that should have access. Create a group `forgejo_admins` for the people who should be Forgejo admins.
2. Add it as an authentication source from the CLI (no one can reach the admin UI before the first sign-in). Paste the client secret at the prompt so it stays out of shell history:
   ```sh
   read -rs CLIENT_SECRET
   docker compose exec forgejo forgejo admin auth add-oauth \
     --name pocketid --provider openidConnect \
     --key CLIENT_ID --secret "$CLIENT_SECRET" \
     --auto-discover-url https://id.your.tld/.well-known/openid-configuration \
     --scopes openid --scopes email --scopes profile --scopes groups \
     --group-claim-name groups --admin-group forgejo_admins \
     --skip-local-2fa
   unset CLIENT_SECRET
   ```
3. Visit https://forgejo.your.tld/ and sign in with Pocket ID. Members of `forgejo_admins` become site admins at each sign-in.

If Pocket ID is ever unavailable, administer from the host with `docker compose exec forgejo forgejo admin ...` (users, auth sources, regenerating hooks). If you need the web UI, turn the password form back on temporarily in a `compose.override.yaml` (git ignores it), then delete the file and run `docker compose up -d` again when done:

```yaml
services:
  forgejo:
    environment:
      FORGEJO__service__ENABLE_INTERNAL_SIGNIN: true
```

A local account to sign in with: `docker compose exec forgejo forgejo admin user create --admin --username NAME --email EMAIL --random-password`.

### Git over SSH

Add your public key under Settings > SSH / GPG keys in Forgejo, then on each client add to `~/.ssh/config`:

```
Host forgejo-ssh.your.tld
  User git
  ProxyCommand cloudflared access ssh --hostname %h
```

Clone with the SSH URL Forgejo shows, e.g. `git clone git@forgejo-ssh.your.tld:owner/repo.git`. Test with `ssh -T git@forgejo-ssh.your.tld`.

## Notes

* Don't put a Cloudflare Access application in front of `forgejo.your.tld`: git over HTTPS, LFS and API tokens can't get through its login page, and Forgejo does its own OIDC. The SSH hostname can take one if you want an extra gate: `cloudflared access ssh` then opens a browser sign-in on first use and caches the token.
* Cloudflare limits a request body to 100 MB on the Free plan, so very large pushes or LFS uploads over HTTPS can fail with 413. Push those over SSH, which streams through the tunnel without that limit.
* `FORGEJO_SECRET_KEY` encrypts secrets stored in the database (2FA, the Pocket ID client secret). Back it up with the data; if it changes, those break.
* Everything Forgejo writes, including `app.ini` (with its generated `INTERNAL_TOKEN` and JWT secrets) and the SSH host key, lives in the `forgejo-data` volume. Back up that volume and the database together:
  ```sh
  docker compose exec -T postgres pg_dump -U forgejo -Fc forgejo > forgejo-$(date +%F).dump
  docker run --rm -v forgejo_forgejo-data:/data:ro -v "$PWD":/backup busybox tar czf /backup/forgejo-data-$(date +%F).tgz -C /data .
  ```
* The image is pinned to `15-rootless`, the current LTS (supported until about mid-2027). Watchtower applies its point releases. A major upgrade runs one-way database migrations and can't be rolled back without a backup, so take one, read the release notes, then bump the tag by hand. Upstream supports jumping from one LTS to the next.
* Postgres (`18-alpine`) is only updated within major 18; a major upgrade needs a dump and restore.
* Mail is off, so there are no password resets or email notifications. Accounts come from Pocket ID and local passwords aren't accepted, so password resets aren't needed. To add mail, set `FORGEJO__mailer__*` in `compose.yml`.
* Forgejo Actions are enabled but do nothing until a runner is registered. A runner executes untrusted workflow code, so it belongs on its own VM rather than this one.
