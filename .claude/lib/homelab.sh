# Shared helpers for the homelab API wrappers in .claude/skills/*/scripts/.
# Sourced, not executed. Bash only (uses process substitution).
#
# Site settings (URLs, usernames) come from a git-ignored env file:
#   $HOMELAB_ENV, else <repo>/homelab.local.env, else ~/.config/homelab/homelab.env
# Secrets come from the desktop keyring (libsecret / secret-tool), attributes
# service=homelab key=<name>, or from an env var override (see hl_secret).
# Secrets are passed to curl through a config file descriptor, never on the
# command line, and are never printed.

set -euo pipefail

HL_REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

hl_die() { printf '%s\n' "$*" >&2; exit 1; }

hl_load_env() {
  local f
  for f in "${HOMELAB_ENV:-}" "$HL_REPO_ROOT/homelab.local.env" "$HOME/.config/homelab/homelab.env"; do
    if [[ -n "$f" && -r "$f" ]]; then
      set -a; . "$f"; set +a
      return 0
    fi
  done
  hl_die "No site config. Copy homelab.env.example to homelab.local.env (repo root) and fill it in."
}

# hl_require VAR... : fail with a clear message if a setting is empty.
hl_require() {
  local v
  for v in "$@"; do
    [[ -n "${!v:-}" ]] || hl_die "$v is not set in homelab.local.env"
  done
}

# hl_secret <key> <ENV_OVERRIDE_VAR> : print a secret to stdout (for capture only).
hl_secret() {
  local key=$1 override=${2:-}
  if [[ -n "$override" && -n "${!override:-}" ]]; then
    printf '%s' "${!override}"; return 0
  fi
  command -v secret-tool >/dev/null || hl_die "secret-tool not found; set $override instead."
  secret-tool lookup service homelab key "$key" 2>/dev/null \
    || hl_die "Secret '$key' is not in the keyring. Store it with: .claude/lib/hl-secret set $key"
}

# Escape a value for a double-quoted curl config string.
hl_curl_quote() { local s=${1//\\/\\\\}; printf '"%s"' "${s//\"/\\\"}"; }

# jq filter that hides secret-looking values. UniFi marks secret fields with
# an x_ prefix; HA puts access tokens in attributes and entity_picture URLs.
# Values are also masked by shape wherever they appear (template output and
# logs are plain text): JWTs and 64-hex tokens such as HA camera tokens.
HL_REDACT='
  def r: if type == "object" then
      with_entries(
        if (.key | test("^x_|passw|passphrase|secret|token|private_?key|api_?key|psk|authkey"; "i"))
           and (.value | type) == "string" and (.value | length) > 0
        then .value = "<redacted>" else .value |= r end)
    elif type == "array" then map(r)
    elif type == "string" then
      gsub("(?<k>[?&](token|access_token|api_key)=)[^&\"]+"; "\(.k)<redacted>")
      | gsub("eyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}"; "<redacted-jwt>")
      | gsub("\\b[0-9a-fA-F]{64}\\b"; "<redacted-hex64>")
    else . end;
  r'

# hl_redact : filter stdin. JSON is redacted and compacted; anything else
# passes through (with token= query values masked).
hl_redact() {
  local body
  body=$(cat)
  if [[ -n "$body" ]] && jq -e . >/dev/null 2>&1 <<<"$body"; then
    jq -c "$HL_REDACT" <<<"$body"
  else
    sed -E -e 's/([?&](token|access_token|api_key)=)[^&" ]+/\1<redacted>/g' \
      -e 's/eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/<redacted-jwt>/g' \
      -e 's/\b[0-9a-fA-F]{64}\b/<redacted-hex64>/g' <<<"$body"
  fi
}

hl_usage_common='
Methods: get | post | put | patch | delete   (lowercase)
  <path>          API path, appended to the base URL
  key=value ...   query parameters (URL-encoded for you)
  --data JSON     request body; --data @file or --data - (stdin) also work
  --raw           skip redaction (never use on responses that may hold secrets)
Output is compact JSON with secret-looking values replaced by "<redacted>".'

# hl_request <base_url> <curl-auth-config-line(s)> <method> <path> [k=v ...] [--data X] [--raw]
# Exit status follows HTTP: non-2xx prints the body to stderr and exits 22.
hl_request() {
  local base=$1 auth=$2 method=$3 path=$4; shift 4
  local -a qs=() data=() extra=()
  local raw=0
  while (($#)); do
    case $1 in
      --data) [[ $# -ge 2 ]] || hl_die "--data needs a value"
              case $2 in
                -) data=(--data-binary @-) ;;
                @*) data=(--data-binary "$2") ;;
                *) data=(--data-binary "$2") ;;
              esac; shift 2 ;;
      --raw) raw=1; shift ;;
      --header) extra+=(-H "$2"); shift 2 ;;
      *=*) qs+=("$(jq -rn --arg k "${1%%=*}" --arg v "${1#*=}" '"\($k|@uri)=\($v|@uri)"')"); shift ;;
      *) hl_die "Unexpected argument: $1" ;;
    esac
  done
  case $method in
    get|post|put|patch|delete) ;;
    *) hl_die "Method must be one of get|post|put|patch|delete" ;;
  esac
  [[ $path == /* ]] || path="/$path"
  local url="${base%/}$path"
  if ((${#qs[@]})); then
    local IFS='&'
    if [[ $url == *\?* ]]; then url+="&${qs[*]}"; else url+="?${qs[*]}"; fi
    unset IFS
  fi
  local -a tls=()
  [[ "${HL_INSECURE:-0}" == 1 ]] && tls=(--insecure)

  local tmp code
  tmp=$(mktemp)
  # RETURN traps are global: clear it on first run so callers' returns don't re-fire it.
  trap 'rm -f "${tmp:-}"; trap - RETURN' RETURN
  code=$(curl -sS -o "$tmp" -w '%{http_code}' -X "${method^^}" "${tls[@]}" \
    --config <(printf '%s\n' "$auth") \
    -H 'Accept: application/json' -H 'Content-Type: application/json' \
    "${extra[@]}" "${data[@]}" --max-time "${HL_TIMEOUT:-60}" "$url") || { rm -f "$tmp"; hl_die "curl failed for ${method^^} $path"; }

  if [[ $code != 2?? ]]; then
    printf 'HTTP %s for %s %s\n' "$code" "${method^^}" "$path" >&2
    hl_redact <"$tmp" | head -c 4000 >&2; echo >&2
    rm -f "$tmp"
    exit 22
  fi
  if ((raw)); then cat "$tmp"; else hl_redact <"$tmp"; fi
}
