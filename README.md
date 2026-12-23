## Overview

IaC for my home lab

## Core Services

* `agents`: bridge between Forgejo and GitHub for AI agents
* `dns`: AdGuard Home with unbound
* `forgejo`: Forgejo
* `ntfy`: ntfy
* `nvr`: Frigate
* `pagewatch`: watches a web page and sends ntfy alerts
* `pocketid`: Pocket ID
* `rivianmate`: RivianMate
* `rivolt`: Rivolt
* `rustdesk`: RustDesk server
* `vaultwarden`: Vaultwarden
* `xo`: Xen Orchestra

## Common Services

* acme.sh
* cloudflared
* watchtower

## Instructions

Spin up AL2023 VM with the user-data.yaml in cloud-init, clone to /opt/homelab, then `git sparse-checkout set common <dir>` where `<dir>` is the service that will run on that machine, then `cd /opt/homelab/<dir>` and follow the readme.
