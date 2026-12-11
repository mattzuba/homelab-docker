## Intro

This is a Docker Compose setup for a small page watcher: it checks the signed-in Rivian account page (`https://rivian.com/account`) every few hours and sends an [ntfy](https://ntfy.sh) notification when a tile matching `WATCH_PATTERN` appears under "Your journey". Also includes Watchtower.

The stack is one `python:3-alpine` container running `pagewatch.py` (standard library only, no browser). There is no web UI and nothing is published on the host; it only makes outbound HTTPS requests.

## How it works

* The account page's tiles are rendered on Rivian's server, so a plain HTTP request returns them as `<h3>` headings under the "Your journey" `<h2>`.
* The session comes from the GraphQL gateway the Rivian app signs in through: password plus an authenticator code generated locally from `RIVIAN_TOTP_SECRET`. The website accepts that session as its `u-sess` cookie.
* The session is kept in the `pagewatch-state` volume and reused. The script signs in again only when the page stops accepting it, at most once per check and never more than once every 30 minutes.

## Prereqs

* A Rivian account that uses an authenticator app for two-factor sign-in, and that authenticator's secret
* An ntfy server and a token that can write to the topic

## Instructions

1. Clone the repo
2. Copy .env.example to .env and fill in the Rivian account and ntfy settings. Keep it `root:root` mode `0600`
3. Run `docker compose config -q` to check the file (without `-q` it prints the secrets)
4. Run `docker compose up -d`
5. Run `docker compose exec pagewatch python /app/pagewatch.py --test-notify` to send a test notification
6. Check `docker compose logs pagewatch`: the first check logs `ok: N tiles, pattern not present` and sends a low-priority "watching" notification that lists the current tiles

## Notifications

| When | Priority |
|---|---|
| The watched text appears on the page (repeated daily while it stays) | urgent |
| The set of "Your journey" tiles changes | default |
| Three checks in a row fail (sign-in refused, page layout changed, network) | high |
| Checks work again after that | low |
| First successful check | low |
| Every later check that does not find the watched text (a heartbeat: if these stop, the watcher has) | low |

## Notes

* Text matching ignores `<script>` content on purpose. The page ships every translation string to every visitor, including the title of tiles that are not shown, so matching the raw HTML would always find it.
* `docker compose exec pagewatch python /app/pagewatch.py --once --dry-run` runs one check and prints what it would send. It still updates the saved state.
* To start over (forget the session and the last-seen tiles): `docker compose down`, `docker volume rm pagewatch_pagewatch-state`, `docker compose up -d`.
* After a `git pull` that changes `pagewatch.py`, run `docker compose restart pagewatch`.
* The password and the authenticator secret sit together in `.env`, which is both sign-in factors in one file. Run this only on a host that publishes nothing.
* This relies on Rivian's unofficial gateway and page markup. Either can change without notice; the failure notification is how you find out.
