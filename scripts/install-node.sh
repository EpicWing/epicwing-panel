#!/usr/bin/env bash
# EpicWing node installer.
# Installs the node agent on this machine, sets up its hardened systemd unit and
# enrolls it with a panel. Run as root on the node. Safe to run again: an existing
# enrollment and policy are kept unless --force is given.
set -euo pipefail

AGENT_USER="epicwing"
BIN_DIR="/opt/epicwing"
CONF_DIR="/etc/epicwing-agent"
DATA_DIR="/var/lib/epicwing"
UNIT="/etc/systemd/system/epicwing-agent.service"

PANEL=""
TOKEN=""
BINARY=""
URL=""
SHA256=""
BIND_IP=""
FORCE=0
SKIP_DOCKER=0
WEB=1
WEB_IP=""
ACME_EMAIL=""
ACME_CA="staging"
UPDATE_POLICY=0

# Web hosting: the node runs one Caddy proxy for the domains of its web servers.
# The image is pinned by digest, the agent refuses it without one.
PROXY_IMAGE="caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0"
WEB_SUBNET="10.213.0.0/16"
WEB_HTTP_PORT=8080
WEB_HTTPS_PORT=8443

die() { echo "Error: $*" >&2; exit 1; }
info() { echo "==> $*"; }
need_value() { [ "$#" -ge 2 ] || die "$1 needs a value."; }

usage() {
  cat <<'USAGE'
EpicWing node installer

Usage:
  install-node.sh --panel <url> --binary <file> [options]
  install-node.sh --panel <url> --url <https-url> --sha256 <hash> [options]

Options:
  --panel <url>     Address of the panel as seen from this node (required)
  --binary <file>   Local agent binary to install
  --url <url>       Download the agent binary from this HTTPS address
  --sha256 <hash>   Expected SHA-256 of the binary
  --token <token>   Enrollment token (or set EPICWING_ENROLL_TOKEN; asked for if omitted)
  --bind-ip <ip>    IPv4 address game servers bind to (default: primary address)
  --force           Enroll again and replace the policy
  --insecure        Allow http:// for local tests only
  --skip-docker     Do not install Docker when it is missing
  --no-web          Leave web hosting (domains with HTTPS) off on this node
  --web-ip <ip>     IPv4 address the web proxy listens on (default: the bind address)
  --acme-email <e>  Email for Let's Encrypt notices (optional)
  --acme-ca <ca>    staging (default, for testing) or production
  --update-policy   Only add what newer releases need (web section, image
                    registries) to an existing policy.json and stop.
                    Other settings in the file stay as they are.
  -h, --help        Show this help

Web hosting needs the ports 80/tcp and 443/tcp free on this node. When something
already listens there, the web section is written with web hosting off.

The agent's enroll command takes the token as a command line argument, so it is
visible in the process list for a moment. Run this on a machine only you can
log in to, and pass the token with EPICWING_ENROLL_TOKEN or let the installer ask for it.
USAGE
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --panel) need_value "$@"; PANEL="$2"; shift 2 ;;
    --binary) need_value "$@"; BINARY="$2"; shift 2 ;;
    --url) need_value "$@"; URL="$2"; shift 2 ;;
    --sha256) need_value "$@"; SHA256="$2"; shift 2 ;;
    --token) need_value "$@"; TOKEN="$2"; shift 2 ;;
    --bind-ip) need_value "$@"; BIND_IP="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --insecure) INSECURE=1; shift ;;
    --skip-docker) SKIP_DOCKER=1; shift ;;
    --no-web) WEB=0; shift ;;
    --web-ip) need_value "$@"; WEB_IP="$2"; shift 2 ;;
    --acme-email) need_value "$@"; ACME_EMAIL="$2"; shift 2 ;;
    --acme-ca) need_value "$@"; ACME_CA="$2"; shift 2 ;;
    --update-policy) UPDATE_POLICY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "Unknown option: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "Run this script as root."

case "$ACME_CA" in
  staging|production) ;;
  *) die "--acme-ca must be staging or production." ;;
esac
if [ -n "$ACME_EMAIL" ] && ! [[ "$ACME_EMAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$ ]]; then
  die "--acme-email is not a valid email address."
fi
case "$WEB_IP" in
  *[!0-9.]*) die "--web-ip must be an IPv4 address." ;;
esac

# Prints what listens on port 80 or 443. Empty output means both are free.
web_ports_busy() {
  if ! command -v ss >/dev/null 2>&1; then
    return 0
  fi
  ss -Hltn 2>/dev/null | awk '$4 ~ /:(80|443)$/ {print "  " $4}' | sort -u
}

# Warns when a route on this host already uses the web subnet (VPN, other bridge).
check_web_subnet() {
  if ip -4 route 2>/dev/null | grep -q '^10\.213\.'; then
    echo "Warning: a route in $WEB_SUBNET exists on this host. Web networks of the agent use" >&2
    echo "this range. Check 'ip -4 route' and set web.subnet in the policy.json if needed." >&2
  fi
}

# Prints the web section of the policy as JSON. $1 is the proxy address (may be
# empty, the agent then uses the bind_ip of the policy), $2 is true or false.
web_section() {
  local ip="$1" enabled="$2"
  printf '{\n'
  printf '    "enabled": %s,\n' "$enabled"
  if [ -n "$ip" ]; then
    printf '    "bind_ip": "%s",\n' "$ip"
  fi
  printf '    "http_port": %s,\n' "$WEB_HTTP_PORT"
  printf '    "https_port": %s,\n' "$WEB_HTTPS_PORT"
  printf '    "subnet": "%s",\n' "$WEB_SUBNET"
  printf '    "proxy_image": "%s",\n' "$PROXY_IMAGE"
  printf '    "proxy_caps": ["NET_BIND_SERVICE"],\n'
  if [ -n "$ACME_EMAIL" ]; then
    printf '    "acme_email": "%s",\n' "$ACME_EMAIL"
  fi
  printf '    "acme_ca": "%s",\n' "$ACME_CA"
  printf '    "data_dir": "%s/proxy"\n' "$DATA_DIR"
  printf '  }'
}

# Decides whether web hosting can be on and explains why not. Prints true or false.
web_enabled_value() {
  local busy
  if [ "$WEB" -eq 0 ]; then
    echo false
    return
  fi
  busy="$(web_ports_busy)"
  if [ -n "$busy" ]; then
    {
      echo "Note: port 80 or 443 is already in use on this node:"
      echo "$busy"
      echo "Web hosting stays off. Free the ports, set web.enabled to true in"
      echo "$CONF_DIR/policy.json and restart the agent to use it later."
    } >&2
    echo false
    return
  fi
  echo true
}

# Adds the web section to an existing policy.json and leaves every other setting
# alone. Returns 0 when the file changed, 10 when there was nothing to do.
merge_web_section() {
  local policy="$1" section="$2" tmp backup
  [ -f "$policy" ] || die "$policy does not exist."
  tmp="$(mktemp)"
  if command -v python3 >/dev/null 2>&1; then
    local rc=0
    python3 -I - "$policy" "$section" "$tmp" <<'PYEOF' || rc=$?
import json
import sys

path, section, out = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(path, encoding="utf-8") as f:
        policy = json.load(f)
except (OSError, ValueError):
    sys.exit(2)
if not isinstance(policy, dict):
    sys.exit(2)
if "web" in policy:
    sys.exit(10)
policy["web"] = json.loads(section)
with open(out, "w", encoding="utf-8") as f:
    json.dump(policy, f, indent=2)
    f.write("\n")
PYEOF
    if [ "$rc" -ne 0 ]; then
      rm -f "$tmp"
      [ "$rc" -eq 10 ] && return 10
      die "Could not read $policy as JSON. Nothing was changed."
    fi
  elif command -v jq >/dev/null 2>&1; then
    if jq -e 'has("web")' "$policy" >/dev/null 2>&1; then
      rm -f "$tmp"
      return 10
    fi
    jq --argjson web "$section" '. + {web: $web}' "$policy" > "$tmp" \
      || { rm -f "$tmp"; die "Could not read $policy as JSON. Nothing was changed."; }
  else
    rm -f "$tmp"
    {
      echo "Neither python3 nor jq is installed, so the web section was not added."
      echo "Add it by hand to $policy:"
      echo "  \"web\": $section"
    } >&2
    return 10
  fi
  backup="$policy.bak-$(date +%Y%m%d-%H%M%S)"
  cp -p "$policy" "$backup"
  chown "root:$AGENT_USER" "$tmp"
  chmod 640 "$tmp"
  mv -f "$tmp" "$policy"
  info "Added the web section to $policy (backup: $backup)"
  return 0
}

# The Pterodactyl egg images moved from ghcr.io/ptero-eggs to ghcr.io/pterodactyl in
# late 2026. Marketplace templates use the new place, so older policies get it added.
# Returns 0 when the file changed, 10 when nothing had to change.
EGG_REGISTRY="ghcr.io/pterodactyl/*"
merge_allowed_images() {
  local policy="$1" tmp backup rc=0
  grep -qF "\"$EGG_REGISTRY\"" "$policy" && return 10
  tmp="$(mktemp)"
  if command -v python3 >/dev/null 2>&1; then
    python3 -I - "$policy" "$EGG_REGISTRY" "$tmp" <<'PYEOF' || rc=$?
import json
import sys

path, entry, out = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(path, encoding="utf-8") as f:
        policy = json.load(f)
except (OSError, ValueError):
    sys.exit(2)
images = policy.get("allowed_images") if isinstance(policy, dict) else None
if not isinstance(images, list):
    sys.exit(2)
if entry in images:
    sys.exit(10)
images.append(entry)
with open(out, "w", encoding="utf-8") as f:
    json.dump(policy, f, indent=2)
    f.write("\n")
PYEOF
  elif command -v jq >/dev/null 2>&1; then
    jq -e --arg e "$EGG_REGISTRY" '.allowed_images | type == "array" and (index($e) | not)' "$policy" >/dev/null 2>&1 \
      || rc=10
    [ "$rc" -eq 0 ] && { jq --arg e "$EGG_REGISTRY" '.allowed_images += [$e]' "$policy" > "$tmp" || rc=2; }
  else
    echo "Neither python3 nor jq is installed. Add \"$EGG_REGISTRY\" to allowed_images in $policy by hand." >&2
    rc=10
  fi
  if [ "$rc" -ne 0 ]; then
    rm -f "$tmp"
    [ "$rc" -eq 10 ] && return 10
    echo "Could not read allowed_images in $policy, it was not changed." >&2
    return 10
  fi
  backup="$policy.bak-$(date +%Y%m%d-%H%M%S)"
  cp -p "$policy" "$backup"
  chown "root:$AGENT_USER" "$tmp"
  chmod 640 "$tmp"
  mv -f "$tmp" "$policy"
  info "Added $EGG_REGISTRY to allowed_images in $policy (backup: $backup)"
  return 0
}

if [ "$UPDATE_POLICY" -eq 1 ]; then
  POLICY="$CONF_DIR/policy.json"
  [ -f "$POLICY" ] || die "No policy found at $POLICY. Install the node first."
  changed=10
  merge_allowed_images "$POLICY" && changed=0
  # Quick look first, so a node that already has the section gets no port notes.
  if grep -q '"web"[[:space:]]*:' "$POLICY"; then
    [ "$changed" -eq 10 ] && info "The policy is up to date, nothing to do."
    exit "$changed"
  fi
  check_web_subnet
  rc=0
  merge_web_section "$POLICY" "$(web_section "$WEB_IP" "$(web_enabled_value)")" || rc=$?
  if [ "$rc" -eq 10 ]; then
    info "The web section was not added."
    exit "$changed"
  fi
  exit "$rc"
fi

[ -n "$PANEL" ] || { usage >&2; die "--panel is required."; }
case "$PANEL" in
  https://*) ;;
  http://*)
    [ "${INSECURE:-0}" = "1" ] || die "--panel must use https://. Use --insecure only for local tests: http:// sends commands and secrets unencrypted."
    echo "WARNING: using http:// without encryption (--insecure)." >&2 ;;
  *) die "--panel must start with https://" ;;
esac
PANEL="${PANEL%/}"
if [ -z "$BINARY" ] && [ -z "$URL" ] && [ ! -x "$BIN_DIR/epicwing-agent" ]; then
  die "Give the agent with --binary <file> or --url <https-url>."
fi
if [ -n "$URL" ]; then
  case "$URL" in
    https://*) ;;
    *) die "--url must start with https://" ;;
  esac
fi

# Read os-release in a subshell so it cannot overwrite this script's variables.
OS_ID="$(. /etc/os-release 2>/dev/null; echo "${ID:-}")"
OS_NAME="$(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-unknown system}")"
# The agent only needs Docker and systemd, so it runs on any modern distro.
# We only warn on systems we have not seen at all.
case "$OS_ID" in
  debian|ubuntu|rocky|almalinux|rhel|centos|fedora|arch|manjaro|opensuse*|sles|sled) ;;
  *) echo "Note: untested on this system ($OS_NAME). The agent needs only Docker and systemd." >&2 ;;
esac

# WSL 2 on Windows (set up by install-windows.ps1). The agent runs as on any Linux,
# but a few things have to be right or game servers are not reachable.
IS_WSL=0
if grep -qi microsoft /proc/sys/kernel/osrelease 2>/dev/null; then
  IS_WSL=1
  info "Running in WSL 2 on Windows"
  [ "$(cat /proc/1/comm 2>/dev/null)" = "systemd" ] \
    || die "systemd does not run in this WSL distribution. Put 'systemd=true' under [boot] in /etc/wsl.conf, run 'wsl --shutdown' in Windows and start again."
  case "$DATA_DIR" in
    /mnt/*) die "--data-dir must be inside the Linux disk, not on a Windows drive ($DATA_DIR): file rights and speed do not work there." ;;
  esac
fi
# Docker from Snap cannot use the data directory (Snap sandbox)
if command -v snap >/dev/null 2>&1 && snap list docker >/dev/null 2>&1; then
  die "Docker from snap is not supported. Install docker.io or Docker CE from the official repository."
fi
# Installs Docker from Docker's own repository (or the distro on Arch and openSUSE).
install_docker() {
  info "Docker is missing, installing it"
  local family="centos"
  case "$OS_ID" in
    debian|ubuntu)
      local script
      script="$(mktemp)"
      curl -fsSL https://get.docker.com -o "$script" || die "Could not download the Docker install script."
      sh "$script" || die "The Docker installation failed."
      rm -f "$script"
      ;;
    fedora|rhel|rocky|almalinux|centos)
      [ "$OS_ID" = "fedora" ] && family="fedora"
      [ "$OS_ID" = "rhel" ] && family="rhel"
      curl -fsSL "https://download.docker.com/linux/$family/docker-ce.repo" \
        -o /etc/yum.repos.d/docker-ce.repo || die "Could not add the Docker repository."
      dnf -y install docker-ce docker-ce-cli containerd.io || die "The Docker installation failed."
      ;;
    arch|manjaro)
      pacman -Sy --noconfirm --needed docker || die "The Docker installation failed."
      ;;
    opensuse*|sles|sled)
      zypper --non-interactive install docker || die "The Docker installation failed."
      ;;
    *)
      die "Docker is not installed and this installer can't install it on $OS_NAME. Install Docker, then run this again."
      ;;
  esac
  systemctl enable --now docker || die "Docker was installed but does not start."
}

command -v curl >/dev/null 2>&1 || die "Required command not found: curl"
if ! command -v docker >/dev/null 2>&1; then
  [ "$SKIP_DOCKER" = "1" ] && die "Docker is not installed (--skip-docker was given)."
  install_docker
fi
for cmd in systemctl docker runuser useradd usermod install sha256sum; do
  command -v "$cmd" >/dev/null 2>&1 || die "Required command not found: $cmd"
done
getent group docker >/dev/null || die "The group 'docker' does not exist. Check the Docker installation."
if ! docker info >/dev/null 2>&1; then
  info "Starting Docker"
  systemctl enable --now docker >/dev/null 2>&1 || true
  docker info >/dev/null 2>&1 || die "Docker is installed but does not run. Check: systemctl status docker"
fi

rc=0
code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "$PANEL/" 2>/dev/null)" || rc=$?
case "$rc" in
  0) ;;
  35|51|58|60|77) die "The HTTPS certificate of the panel is not valid for $PANEL. Use the panel's domain name with a Let's Encrypt certificate, not its IP address." ;;
  6) die "The name in $PANEL can't be resolved. Check the domain and its DNS record." ;;
  *) die "The panel at $PANEL is not reachable from this node (curl error $rc). Check the address and the firewall." ;;
esac
case "$code" in
  ""|000) die "The panel at $PANEL is not reachable from this node." ;;
esac

if [ -z "$BIND_IP" ]; then
  BIND_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i == "src") { print $(i + 1); exit }}')" || true
fi
[ -n "$BIND_IP" ] || die "Could not detect the IP address. Pass --bind-ip."
if [ "$IS_WSL" -eq 1 ] && command -v wslinfo >/dev/null 2>&1; then
  # In the default NAT mode WSL has a private address that nobody outside can reach.
  mode="$(wslinfo --networking-mode 2>/dev/null || true)"
  if [ "$mode" = "nat" ]; then
    die "WSL runs in NAT mode, players could not reach the servers. Set networkingMode=mirrored under [wsl2] in .wslconfig in your Windows user folder, run 'wsl --shutdown' and start again."
  fi
fi
case "$BIND_IP" in
  *[!0-9.]*) die "--bind-ip must be an IPv4 address." ;;
esac

info "Creating user and directories"
if ! id "$AGENT_USER" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$DATA_DIR" \
    --shell "$(command -v nologin || echo /usr/sbin/nologin)" "$AGENT_USER"
fi
usermod -aG docker "$AGENT_USER"
install -d -o root -g root -m 755 "$BIN_DIR"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 700 "$CONF_DIR"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 750 "$DATA_DIR" "$DATA_DIR/servers"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 700 "$DATA_DIR/backups"

if [ -n "$URL" ] || [ -n "$BINARY" ]; then
  tmp="$(mktemp)"
  trap 'rm -f "$tmp"' EXIT
  if [ -n "$URL" ]; then
    info "Downloading the agent"
    curl -fsSL --proto '=https' --tlsv1.2 --max-time 300 -o "$tmp" "$URL"
  else
    [ -f "$BINARY" ] || die "File not found: $BINARY"
    cp "$BINARY" "$tmp"
  fi
  if [ -n "$SHA256" ]; then
    echo "$SHA256  $tmp" | sha256sum -c --status - || die "Checksum of the agent does not match."
  elif [ -n "$URL" ]; then
    echo "Warning: no --sha256 given, the download is not verified." >&2
  fi
  info "Installing the agent to $BIN_DIR"
  install -m 0755 -o root -g root "$tmp" "$BIN_DIR/epicwing-agent.new"
  mv -f "$BIN_DIR/epicwing-agent.new" "$BIN_DIR/epicwing-agent"
fi
"$BIN_DIR/epicwing-agent" version >/dev/null 2>&1 || die "The agent binary does not run on this machine."

[ -n "$WEB_IP" ] || WEB_IP="$BIND_IP"
check_web_subnet
WEB_ENABLED="$(web_enabled_value)"
WEB_SECTION="$(web_section "$WEB_IP" "$WEB_ENABLED")"

POLICY="$CONF_DIR/policy.json"
if [ ! -f "$POLICY" ] || [ "$FORCE" -eq 1 ]; then
  info "Writing $POLICY (bind address $BIND_IP)"
  # Every image used by a bundled egg must be listed in allowed_images.
  # An entry ending in /* allows every image below that path (marketplace servers).
  # Also pin images by hash in image_digests, otherwise the image runs unpinned by its tag.
  cat > "$POLICY" <<POLICYEOF
{
  "allowed_images": [
    "nginx:1.27-alpine",
    "ghcr.io/ptero-eggs/*",
    "ghcr.io/pterodactyl/*",
    "ghcr.io/ptero-eggs/yolks:mono_latest",
    "ghcr.io/ptero-eggs/yolks:java_22",
    "ghcr.io/ptero-eggs/yolks:java_25",
    "ghcr.io/ptero-eggs/yolks:python_3.12",
    "ghcr.io/ptero-eggs/yolks:nodejs_22",
    "ghcr.io/ptero-eggs/yolks:nodejs_24",
    "ghcr.io/pyrodactyl-oss/images:java_25",
    "ghcr.io/ptero-eggs/steamcmd:debian",
    "ghcr.io/pterodactyl/installers:alpine",
    "ghcr.io/ptero-eggs/installers:alpine",
    "ghcr.io/parkervcp/installers:alpine",
    "ghcr.io/ptero-eggs/installers:debian"
  ],
  "image_digests": {
    "ghcr.io/ptero-eggs/yolks:mono_latest": "sha256:327404b6358bdc3b558587713b21fbc1719c10b369a38f32b33045954ab4627b",
    "ghcr.io/ptero-eggs/yolks:python_3.12": "sha256:196fee6764133099f82971c8e2fced2f0075c94930e90860c43f5e6619a7d575",
    "ghcr.io/ptero-eggs/yolks:nodejs_22": "sha256:23e4eeec6706fad7d0486081ffdd6fd26d745802d34bee3e101b86d8758cce69",
    "ghcr.io/ptero-eggs/yolks:nodejs_24": "sha256:5c5a3e74fb39f25c2dc65851ca7255d7e739af54d94c6df46cdb91a496ee51f4",
    "ghcr.io/ptero-eggs/yolks:java_22": "sha256:3d71f6ebbfdae46e46d39b499533b7829e2272cb84b4950164110f6c6bddd27c",
    "ghcr.io/ptero-eggs/yolks:java_25": "sha256:afbe93630fc543361cd463630335fc04d799d52e1e87ca8d87005938e0508ad2",
    "ghcr.io/ptero-eggs/steamcmd:debian": "sha256:c8a93dc0e256d1dba10aed6a0d8d6e739d4f1809f4e3b7428d0c01adc6e6e68b",
    "ghcr.io/ptero-eggs/installers:debian": "sha256:084e7a28d9902d054b35bcad7c547bcd3b5739040b9e0f5bfe63bb18ce021423"
  },
  "port_min": 1024,
  "port_max": 65535,
  "bind_ip": "$BIND_IP",
  "data_dir": "$DATA_DIR/servers",
  "image_caps": {
    "nginx:1.27-alpine": ["CHOWN", "SETUID", "SETGID"]
  },
  "web": $WEB_SECTION
}
POLICYEOF
  chown "root:$AGENT_USER" "$POLICY"
  chmod 640 "$POLICY"
else
  info "Keeping the existing $POLICY"
  merge_web_section "$POLICY" "$WEB_SECTION" || true
fi

info "Writing the systemd unit"
cat > "$UNIT" <<'UNITEOF'
[Unit]
Description=EpicWing node agent
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=simple
User=epicwing
Group=epicwing
SupplementaryGroups=docker
Environment=EPICWING_AGENT_CONFIG=/etc/epicwing-agent/config.json
Environment=DOCKER_CONFIG=/etc/epicwing-agent/docker-none
ExecStart=/opt/epicwing/epicwing-agent run
Restart=always
RestartSec=5

# Hardening: the agent may only write below /var/lib/epicwing and gets no new privileges.
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/epicwing
ProtectHome=true
PrivateTmp=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true
LockPersonality=true

[Install]
WantedBy=multi-user.target
UNITEOF
systemctl daemon-reload

CONFIG="$CONF_DIR/config.json"
if [ -f "$CONFIG" ] && [ "$FORCE" -eq 0 ]; then
  info "Already enrolled, keeping $CONFIG (use --force to enroll again)"
else
  # Take the token from the environment if --token was not given
  [ -n "$TOKEN" ] || TOKEN="${EPICWING_ENROLL_TOKEN:-}"
  if [ -z "$TOKEN" ]; then
    [ -t 0 ] || die "No token given and no terminal to ask on."
    read -rs -p "Enrollment token: " TOKEN
    echo
  fi
  [ -n "$TOKEN" ] || die "No token given."
  if [ -f "$CONFIG" ]; then
    mv "$CONFIG" "$CONFIG.bak-$(date +%Y%m%d-%H%M%S)"
  fi
  info "Enrolling with $PANEL"
  runuser -u "$AGENT_USER" -- "$BIN_DIR/epicwing-agent" enroll \
    --panel "$PANEL" --token "$TOKEN" --config "$CONFIG"
  TOKEN=""
  unset EPICWING_ENROLL_TOKEN
fi

info "Starting the agent"
systemctl enable epicwing-agent >/dev/null 2>&1
systemctl restart epicwing-agent
sleep 3
if ! systemctl is-active --quiet epicwing-agent; then
  journalctl -u epicwing-agent -n 20 --no-pager || true
  die "The agent did not start."
fi

echo
echo "Done. The node should show as online in the panel."
if [ "$IS_WSL" -eq 1 ]; then
  # On Windows the Hyper-V firewall is in front, install-windows.ps1 opens the ports there.
  echo "The Windows installer opens the game ports in the Hyper-V firewall."
else
  echo "Open the ports of your game servers in the firewall, for example:"
  echo "  ufw allow 7777/udp"
  echo "Docker publishes ports itself. If a server is not reachable although it runs,"
  echo "check: iptables -S DOCKER-USER"
fi
if [ "$WEB_ENABLED" = "true" ]; then
  echo
  echo "Web hosting: open 80/tcp and 443/tcp in the firewall, Let's Encrypt needs both:"
  echo "  ufw allow 80/tcp"
  echo "  ufw allow 443/tcp"
  echo "Then turn on web hosting for this node in the panel (node page, Web hosting) and"
  echo "enter $WEB_IP as its public IPv4 address. Certificates come from Let's Encrypt $ACME_CA."
fi
