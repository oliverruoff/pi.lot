#!/usr/bin/env bash
set -Eeuo pipefail

# Full update + deployment script for pi.lot.
# Usage:
#   ./deploy.sh --help
#
# Run setup from the current checkout. Plain deploy.sh updates an existing installation.
# If this script is run elsewhere, the repo is cloned into ./pi.lot by default.
#
# Optional overrides:
#   REPO_URL=https://github.com/oliverruoff/pi.lot.git APP_DIR=/opt/pi.lot ./deploy.sh

REPO_URL="${REPO_URL:-https://github.com/oliverruoff/pi.lot.git}"
BRANCH="${BRANCH:-}"
IMAGE_NAME="${IMAGE_NAME:-pi-lot}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
CONTAINER_NAME="${CONTAINER_NAME:-pi-lot}"
RESTART_POLICY="${RESTART_POLICY:-unless-stopped}"
STOP_TIMEOUT="${STOP_TIMEOUT:-30}"
CONTAINER_TZ="${CONTAINER_TZ:-${TZ:-Europe/Zurich}}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -z "${APP_DIR:-}" ]; then
  if [ -d "$SCRIPT_DIR/.git" ] || [ -f "$SCRIPT_DIR/Dockerfile" ]; then
    APP_DIR="$SCRIPT_DIR"
  else
    APP_DIR="$SCRIPT_DIR/pi.lot"
  fi
fi

if [ -z "${ENV_FILE:-}" ]; then
  if [ -f "$APP_DIR/.env" ]; then
    ENV_FILE="$APP_DIR/.env"
  elif [ -f "$SCRIPT_DIR/.env" ]; then
    ENV_FILE="$SCRIPT_DIR/.env"
  else
    ENV_FILE="$APP_DIR/.env"
  fi
fi

WORKSPACE_DIR="${WORKSPACE_DIR:-$APP_DIR/workspace}"
BACKUP_DIR="${BACKUP_DIR:-$APP_DIR/backups}"
LOCALTIME_FILE="${LOCALTIME_FILE:-/etc/localtime}"
TIMEZONE_FILE="${TIMEZONE_FILE:-/etc/timezone}"
BACKUP_ENABLED="${BACKUP_ENABLED:-true}"
DOCKER_RUN_ARGS="${DOCKER_RUN_ARGS:-}"

log() { printf '\n[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || fail "Missing required command: $1"; }

setup() {
  local choice mode token='' hint='' file=/dev/null
  [[ ! -L "$ENV_FILE" ]] || fail "Please edit the linked $ENV_FILE directly."
  if [[ -f "$ENV_FILE" ]]; then file="$ENV_FILE"; fi
  printf '\nHow would you like to use pi.lot?\n  1  Android app only (default)\n  2  Telegram only\n  3  Both, with shared sessions\n'
  while true; do
    read -rp "Choose an option [1]: " choice || fail "Setup canceled."
    case "$choice" in
      1|android|'') mode=android; break ;;
      2|telegram) mode=telegram; break ;;
      3|both) mode=both; break ;;
    esac
    echo "Enter 1, 2 or 3."
  done
  if [[ "$mode" != android ]]; then
    echo "To get a bot token, send /newbot to @BotFather in Telegram."
    echo "Open your bot and send /start in a private chat before continuing."
    if grep -Eq '^[[:space:]]*(TELEGRAM_BOT_TOKEN|BOT_TOKEN)=[^[:space:]]+' "$file"; then
      hint=' (press Enter to keep the current token)'
    fi
    while true; do
      read -rsp "Bot token$hint: " token || fail "Setup canceled."
      echo
      [[ -z "$token" && -n "$hint" ]] && break
      [[ "$token" =~ ^[0-9]+:[a-zA-Z0-9_-]+$ ]] && break
      echo "Paste the full token, including the number and colon."
    done
  fi

  # Preserve unrelated variables and comments. Never execute .env or pass a token in argv.
  next_env=$(mktemp "$ENV_FILE.XXXXXX")
  awk -v replace="${token:+yes}" '
    /^[[:space:]]*PILOT_(MODE|COMPANION|ANDROID_ONLY)=/ {next}
    replace && /^[[:space:]]*(TELEGRAM_BOT_TOKEN|BOT_TOKEN)=/ {next}
    {print}
  ' "$file" > "$next_env"
  printf 'PILOT_MODE=%s\n' "$mode" >> "$next_env"
  if [[ -n "$token" ]]; then printf 'TELEGRAM_BOT_TOKEN=%s\n' "$token" >> "$next_env"; fi
}

# Query the actual Serve configuration. Never replace another service or enable Funnel.
android_url() {
  local ts=tailscale config target answer
  if ! command -v "$ts" >/dev/null; then ts=/Applications/Tailscale.app/Contents/MacOS/Tailscale; fi
  if ! command -v "$ts" >/dev/null || ! config=$("$ts" serve status --json 2>/dev/null); then
    echo "Connect your server and phone to Tailscale, then run ./deploy.sh pair again." >&2
    echo "You can also use your own HTTPS proxy for http://127.0.0.1:8765." >&2
    return
  fi
  target=$(printf '%s' "$config" | docker exec -i "$CONTAINER_NAME" python -m companion serve-target) || return 1
  if [[ "$target" == https://* ]]; then
    echo "$target"
  elif [[ -z "$target" ]]; then
    echo "Ports 8443–8445 are in use. Run tailscale serve status to check your routes." >&2
  elif [[ -t 0 ]] && read -rp "Enable Tailscale Serve for your tailnet on HTTPS port $target? [y/N] " answer && [[ "$answer" =~ ^([yY]|[yY][eE][sS])$ ]]; then
    "$ts" serve --bg --https="$target" http://127.0.0.1:8765 >&2 || return 1
    target=$("$ts" serve status --json | docker exec -i "$CONTAINER_NAME" python -m companion serve-target) || return 1
    [[ "$target" == https://* ]] || return 1
    echo "$target"
  fi
}

pair() {
  local url="${1:-}" tty=''
  if [[ -z "$url" ]]; then url=$(android_url) || fail "Check Tailscale and run ./deploy.sh pair again."; fi
  if [[ -z "$url" && -t 0 ]]; then
    read -rp "Your HTTPS URL (press Enter for a one-time code only): " url || return 1
  fi
  echo "This one-time code grants full access and expires in 3 minutes. Keep it private."
  if [[ -n "$url" ]]; then
    [[ -t 1 ]] && tty=-t
    echo "Scan the QR code in pi.lot or paste the entire line into Server URL. Check the address and tap Connect."
    docker exec $tty "$CONTAINER_NAME" python -m companion pair --url "$url"
  else
    echo "Enter the HTTPS URL of your server and this code in the app."
    echo "For a QR code with your own address, run ./deploy.sh pair https://your-server.example"
    docker exec "$CONTAINER_NAME" python -m companion pair
  fi
}

action="${1:-}"
case "$action" in
  -h|--help)
    echo "./deploy.sh                         Update and start pi.lot"
    echo "./deploy.sh setup                   Set up pi.lot or change chat clients"
    echo "./deploy.sh pair [https://server]   Pair an Android device"
    echo "./deploy.sh unpair                  Revoke access for all Android devices"
    exit ;;
  setup|''|pair|unpair) ;;
  *) fail "Unknown command. Run ./deploy.sh --help for available commands." ;;
esac
need docker
docker info >/dev/null 2>&1 || fail "Cannot reach Docker. Start Docker and try again."
case "$action" in
  pair|unpair)
    docker exec "$CONTAINER_NAME" test -S /tmp/pilot-live/pair.sock ||
      fail "Android is unavailable. Run ./deploy.sh setup and choose Android or Both."
    if [[ "$action" == unpair ]]; then exec docker exec "$CONTAINER_NAME" python -m companion unpair; fi
    pair "${2:-}"
    exit ;;
esac
need git

if [ ! -d "$APP_DIR/.git" ]; then
  if [ -e "$APP_DIR" ] && [ "$(find "$APP_DIR" -mindepth 1 -maxdepth 1 2>/dev/null | head -n 1)" ]; then
    fail "$APP_DIR exists but is not a git checkout and is not empty. Set APP_DIR to an empty/new directory, e.g. APP_DIR=$SCRIPT_DIR/pi.lot ./deploy.sh"
  fi
  log "Cloning $REPO_URL into $APP_DIR"
  mkdir -p "$(dirname "$APP_DIR")"
  git clone --branch "${BRANCH:-main}" "$REPO_URL" "$APP_DIR"
fi

cd "$APP_DIR"

# Only commit new settings and retire the previous container after the new
# service is ready. A failed build, backup or startup must leave a usable setup.
next_env="$ENV_FILE"
backup_tmp=''
candidate=''
previous=''
was_running=false
cleanup() {
  set +e
  if [[ -n "$candidate" ]]; then docker rm -f "$candidate" >/dev/null; fi
  if [[ -n "$previous" ]]; then
    log "Restoring the previous pi.lot container"
    docker rename "$previous" "$CONTAINER_NAME"
    if [[ "$was_running" == true ]]; then docker start "$CONTAINER_NAME" >/dev/null; fi
  fi
  if [[ "$next_env" != "$ENV_FILE" ]]; then rm -f "$next_env"; fi
  if [[ -n "$backup_tmp" ]]; then rm -f "$backup_tmp"; fi
}
trap cleanup EXIT

if [[ -z "$action" && -f "$ENV_FILE" ]]; then
  BRANCH="${BRANCH:-$(git branch --show-current)}"
  [[ -n "$BRANCH" ]] || fail "Detached HEAD. Set BRANCH or use ./deploy.sh setup."
  log "Updating $BRANCH in $APP_DIR"
  git fetch origin "$BRANCH"
  git checkout "$BRANCH"
  git pull --ff-only origin "$BRANCH"
elif [[ "$action" == setup || -t 0 ]]; then
  action=setup
  setup
else
  next_env=$(mktemp "$ENV_FILE.XXXXXX")
  printf 'PILOT_MODE=android\n' > "$next_env"
fi
mkdir -p "$WORKSPACE_DIR"

if grep -Eq '^PILOT_DATA_DIR=/data(/|$)?' "$next_env"; then
  log "WARNING: $ENV_FILE sets PILOT_DATA_DIR=/data, but this script mounts $WORKSPACE_DIR to /workspace. Change PILOT_DATA_DIR to /workspace/data or mount /data too."
fi

log "Building Docker image ${IMAGE_NAME}:${IMAGE_TAG}"
# Reuse dependency layers while setting up. Explicit updates still refresh pi.
if [[ "$action" == setup ]]; then
  docker build -t "${IMAGE_NAME}:${IMAGE_TAG}" "$APP_DIR"
else
  docker build --pull --build-arg "CACHEBUST=$(date +%s)" -t "${IMAGE_NAME}:${IMAGE_TAG}" "$APP_DIR"
fi
mode=$(docker run --rm --env-file "$next_env" "${IMAGE_NAME}:${IMAGE_TAG}" python -m pilot.config)
log "pi.lot · $mode"
if [[ "$mode" == android || "$mode" == both ]]; then
  docker build -f "$APP_DIR/companion/Dockerfile" --build-arg "BASE=${IMAGE_NAME}:${IMAGE_TAG}" \
    -t "${IMAGE_NAME}:${IMAGE_TAG}-companion" "$APP_DIR"
  IMAGE_TAG="${IMAGE_TAG}-companion"
  DOCKER_RUN_ARGS="$DOCKER_RUN_ARGS -p 127.0.0.1:8765:8765 -v ${CONTAINER_NAME}-vault-keys:/var/lib/pilot-keys"
  if [[ "$mode" == android ]]; then
    DOCKER_RUN_ARGS="$DOCKER_RUN_ARGS -e TELEGRAM_BOT_TOKEN= -e BOT_TOKEN="
  fi
fi

TZ_ARGS=(-e TZ="$CONTAINER_TZ")
if [ -f "$LOCALTIME_FILE" ]; then
  TZ_ARGS+=(-v "$LOCALTIME_FILE:/etc/localtime:ro")
else
  log "WARNING: $LOCALTIME_FILE not found; relying on TZ=$CONTAINER_TZ"
fi
if [ -f "$TIMEZONE_FILE" ]; then
  TZ_ARGS+=(-v "$TIMEZONE_FILE:/etc/timezone:ro")
else
  log "WARNING: $TIMEZONE_FILE not found; relying on TZ=$CONTAINER_TZ"
fi

log "Preparing $CONTAINER_NAME with timezone $CONTAINER_TZ"
# shellcheck disable=SC2086 # DOCKER_RUN_ARGS is intentionally word-split for optional extra docker args.
candidate=$(docker create \
  --restart "$RESTART_POLICY" \
  --env-file "$next_env" \
  "${TZ_ARGS[@]}" \
  -v "$WORKSPACE_DIR:/workspace" \
  $DOCKER_RUN_ARGS \
  "${IMAGE_NAME}:${IMAGE_TAG}")

if docker ps -a --format '{{.Names}}' | grep -Fx "$CONTAINER_NAME" >/dev/null; then
  mount='{{range .Mounts}}{{if eq .Destination "/workspace"}}{{.Type}}:{{.Source}}{{end}}{{end}}'
  current=$(docker inspect -f "$mount" "$CONTAINER_NAME")
  [[ -n "$current" && "$current" == "$(docker inspect -f "$mount" "$candidate")" ]] ||
    fail "The existing workspace ($current) differs from $WORKSPACE_DIR. Set WORKSPACE_DIR to the existing bind mount and retry."
  was_running=$(docker inspect -f '{{.State.Running}}' "$CONTAINER_NAME")
  log "Stopping existing container $CONTAINER_NAME"
  docker rename "$CONTAINER_NAME" "$CONTAINER_NAME-previous-$$"
  previous="$CONTAINER_NAME-previous-$$"
  docker stop --time "$STOP_TIMEOUT" "$previous" >/dev/null

  # pi stores installed Git packages and the model cache outside /workspace.
  changes=$(docker diff "$previous")
  for path in /root/.pi/agent/{git,models-store.json}; do
    if grep -Fxq "A $path" <<< "$changes"; then
      docker cp "$previous:$path" - | docker cp - "$candidate:/root/.pi/agent/"
    fi
  done
fi

if [[ "$BACKUP_ENABLED" == true ]]; then
  mkdir -p "$BACKUP_DIR"
  BACKUP_FILE="$BACKUP_DIR/${CONTAINER_NAME}-workspace.tar.gz"
  backup_tmp=$(mktemp "$BACKUP_FILE.XXXXXX")
  log "Backing up workspace to $BACKUP_FILE"
  # Linux host users cannot read root-owned pi credentials. Archive from a
  # read-only mount and keep the resulting private file owned by the caller.
  docker run --rm --network none -v "$WORKSPACE_DIR:/workspace:ro" \
    --entrypoint tar "${IMAGE_NAME}:${IMAGE_TAG}" -czf - -C /workspace . > "$backup_tmp"
  mv "$backup_tmp" "$BACKUP_FILE"
fi

docker rename "$candidate" "$CONTAINER_NAME"
docker start "$candidate" >/dev/null

log "Waiting for pi.lot to start…"
for ((i=0; i<60; i++)); do
  if docker logs --tail 50 "$CONTAINER_NAME" 2>&1 | grep -Fx "pi.lot ready ($mode)" >/dev/null; then break; fi
  if [[ $(docker inspect -f '{{.State.Status}}' "$CONTAINER_NAME") != running ]]; then
    fail "Startup failed. Check the client settings and try again."
  fi
  sleep 1
done
(( i < 60 )) || fail "pi.lot did not start within 60 seconds."
if [[ "$next_env" != "$ENV_FILE" ]]; then mv "$next_env" "$ENV_FILE"; fi
trap - EXIT
if [[ -n "$previous" ]]; then docker rm "$previous" >/dev/null; fi

log "pi.lot · $mode"
if [[ "$mode" != android ]]; then
  echo "If you haven't yet, send /start to your bot in a private chat. The first user becomes the owner."
fi
if [[ "$mode" == android && "$action" == setup && -t 0 && -t 1 ]]; then
  pair
elif [[ "$mode" != telegram ]]; then
  echo "To pair the Android app, run ./deploy.sh pair on this server."
fi
echo "Need an AI model? Send /connect in chat to choose a provider and model."
