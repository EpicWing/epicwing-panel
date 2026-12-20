#!/usr/bin/env bash
# Builds the agent exactly like .github/workflows/release.yml and writes the checksums
# into install.sh and install-windows.ps1. The builds are reproducible (same Go
# version from agent/go.mod, -trimpath, empty build ID), so the files on the release
# page get the same checksums. The release workflow checks that they match.
#
# Run it after the last change to agent/ and before tagging:
#   scripts/agent-checksums.sh          writes the checksums
#   scripts/agent-checksums.sh --check  only compares, exit 1 on a difference
set -euo pipefail

cd "$(dirname "$0")/.."
check=0
[ "${1:-}" = "--check" ] && check=1

tag="$(sed -n 's/^VERSION="\(v[^"]*\)"$/\1/p' scripts/install.sh)"
[ -n "$tag" ] || { echo "no VERSION in scripts/install.sh" >&2; exit 1; }
version="${tag#v}"
win_version="$(sed -n "s/^ *\$Version = '\([^']*\)'$/\1/p" scripts/install-windows.ps1)"
if [ "$win_version" != "$version" ]; then
  echo "install.sh has $version, install-windows.ps1 has $win_version" >&2
  exit 1
fi

out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT

build() { # goos goarch file
  (cd agent && CGO_ENABLED=0 GOOS="$1" GOARCH="$2" go build -trimpath -buildvcs=false \
    -ldflags="-s -w -buildid= -X main.version=${version}" -o "$out/$3" .)
  sha256sum "$out/$3" | cut -d' ' -f1
}

amd64="$(build linux amd64 epicwing-agent-linux-amd64)"
arm64="$(build linux arm64 epicwing-agent-linux-arm64)"
windows="$(build windows amd64 epicwing-agent-windows-amd64.exe)"
echo "agent $version"
echo "  linux-amd64    $amd64"
echo "  linux-arm64    $arm64"
echo "  windows-amd64  $windows"

if [ "$check" = 1 ]; then
  ok=1
  grep -q "^AGENT_SHA256_AMD64=\"$amd64\"$" scripts/install.sh || { echo "install.sh: amd64 differs" >&2; ok=0; }
  grep -q "^AGENT_SHA256_ARM64=\"$arm64\"$" scripts/install.sh || { echo "install.sh: arm64 differs" >&2; ok=0; }
  grep -qi "^ *\$AgentSha256 = '$windows'$" scripts/install-windows.ps1 \
    || { echo "install-windows.ps1: checksum differs" >&2; ok=0; }
  [ "$ok" = 1 ] && echo "checksums match"
  [ "$ok" = 1 ]
  exit
fi

sed -i "s/^AGENT_SHA256_AMD64=\".*\"$/AGENT_SHA256_AMD64=\"$amd64\"/" scripts/install.sh
sed -i "s/^AGENT_SHA256_ARM64=\".*\"$/AGENT_SHA256_ARM64=\"$arm64\"/" scripts/install.sh
sed -i "s/^\( *\)\$AgentSha256 = '.*'$/\1\$AgentSha256 = '$windows'/" scripts/install-windows.ps1
echo "written to scripts/install.sh and scripts/install-windows.ps1"
