#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

root_ca_hash=$(openssl x509 -in .secrets/root-ca.crt -pubkey -noout \
  | openssl pkey -pubin -outform der \
  | openssl dgst -sha256 -binary \
  | openssl base64)

exec "${BROWSER:-chromium}" \
  --user-data-dir="$PWD/.secrets/browser" \
  --no-first-run \
  --host-resolver-rules="MAP git.lab.test 192.168.100.10, MAP ci.lab.test 192.168.100.10, MAP secrets.lab.test 192.168.100.11" \
  --ignore-certificate-errors-spki-list="$root_ca_hash" \
  https://git.lab.test https://ci.lab.test:8443 https://secrets.lab.test
