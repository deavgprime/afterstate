#!/bin/sh
# CI-only tools are installed outside the source tree.
set -eu
: "${TOOL_BIN:?set TOOL_BIN to a private tool directory}"
mkdir -p "$TOOL_BIN"
GOBIN="$TOOL_BIN" go install github.com/rhysd/actionlint/cmd/actionlint@v1.7.12
GOBIN="$TOOL_BIN" go install golang.org/x/vuln/cmd/govulncheck@v1.10.0
GOBIN="$TOOL_BIN" go install github.com/zricethezav/gitleaks/v8@v8.30.1
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT HUP INT TERM
curl --fail --silent --show-error --location \
  https://github.com/golangci/golangci-lint/releases/download/v2.16.0/golangci-lint-2.16.0-linux-amd64.tar.gz \
  --output "$temporary/golangci.tar.gz"
echo "9bb2f6f4a1d527a30f4dbf185efcb6435e86578f3bef62eb0a476467ca15e758  $temporary/golangci.tar.gz" | sha256sum --check --status
tar -xzf "$temporary/golangci.tar.gz" -C "$temporary"
cp "$temporary/golangci-lint-2.16.0-linux-amd64/golangci-lint" "$TOOL_BIN/golangci-lint"
curl --fail --silent --show-error --location \
  https://github.com/zizmorcore/zizmor/releases/download/v1.33.1/zizmor-x86_64-unknown-linux-gnu.tar.gz \
  --output "$temporary/zizmor.tar.gz"
echo "3e6a301c7a820a2501915f5a9de8c0486da82bdec7965f068477538a98743d43  $temporary/zizmor.tar.gz" | sha256sum --check --status
tar -xzf "$temporary/zizmor.tar.gz" -C "$temporary"
cp "$temporary/zizmor" "$TOOL_BIN/zizmor"
