#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

key_hash() {
  openssl x509 -in "$1" -pubkey -noout \
    | openssl pkey -pubin -outform der \
    | openssl dgst -sha256 -binary \
    | openssl base64
}

root_ca=$(key_hash .secrets/root-ca.crt)
gateway_ca=$(key_hash .secrets/gateway-ca.crt)

exec "${BROWSER:-chromium}" \
  --user-data-dir="$PWD/.secrets/browser" \
  --no-first-run \
  --host-resolver-rules="MAP git.lab.test 192.168.100.10, MAP ci.lab.test 192.168.100.10, MAP secrets.lab.test 192.168.100.11, MAP grafana.lab.test 192.168.100.12, MAP ntfy.lab.test 192.168.100.12, MAP *.lab.test 192.168.200.2" \
  --ignore-certificate-errors-spki-list="$root_ca,$gateway_ca" \
  https://git.lab.test https://ci.lab.test:8443 https://secrets.lab.test \
  https://grafana.lab.test https://ntfy.lab.test/alerts https://argocd.lab.test https://app.lab.test
