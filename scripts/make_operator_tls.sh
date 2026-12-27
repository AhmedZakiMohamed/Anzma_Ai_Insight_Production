#!/usr/bin/env bash
# Private CA + server certificate for the connector runtime's operator surface (Core -> runtime, inside the private Docker network).
# Uses only the local `openssl`. Nothing is installed, contacted or modified outside OUT_DIR. Refuses to overwrite existing files.
#
#   scripts/make_operator_tls.sh OUT_DIR                 # new CA (10 years) + server certificate (1 year)
#   scripts/make_operator_tls.sh OUT_DIR --server-only   # RENEW: re-issue only the server certificate from the existing CA
#
# Layout written (mount ONLY what each side needs):
#   OUT_DIR/runtime/server.pem  server.key   -> the runtime  (ANZMA_RUNTIME_OPERATOR_TLS_HOST_DIR, read-only)
#   OUT_DIR/core/ca.pem                      -> Core         (ANZMA_CORE_OPERATOR_CA_HOST_DIR, read-only)  [public certificate only]
#   OUT_DIR/ca/ca.pem  ca.key                -> keep OFFLINE; never mount ca.key into any container
# The server certificate names DNS:connector-runtime (the compose service name Core connects to). Extra names: OPERATOR_TLS_EXTRA_SAN="DNS:a,IP:10.0.0.5".
set -euo pipefail
umask 077
out="${1:?usage: make_operator_tls.sh OUT_DIR [--server-only]}"
mode="${2:-new}"
san="DNS:connector-runtime${OPERATOR_TLS_EXTRA_SAN:+,${OPERATOR_TLS_EXTRA_SAN}}"
command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 1; }
mkdir -p "$out/ca" "$out/runtime" "$out/core"

if [ "$mode" = "--server-only" ]; then
  [ -f "$out/ca/ca.key" ] && [ -f "$out/ca/ca.pem" ] || { echo "no existing CA in $out/ca" >&2; exit 1; }
else
  [ ! -e "$out/ca/ca.key" ] || { echo "refusing to overwrite $out/ca/ca.key (use --server-only to renew the server certificate)" >&2; exit 1; }
  openssl ecparam -genkey -name prime256v1 -noout -out "$out/ca/ca.key"
  openssl req -x509 -new -key "$out/ca/ca.key" -sha256 -days 3650 -subj "/CN=Anzma operator CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" -out "$out/ca/ca.pem"
  cp "$out/ca/ca.pem" "$out/core/ca.pem"
fi

[ ! -e "$out/runtime/server.key" ] || { echo "refusing to overwrite $out/runtime/server.key: move it away first" >&2; exit 1; }
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
openssl ecparam -genkey -name prime256v1 -noout -out "$out/runtime/server.key"
openssl req -new -key "$out/runtime/server.key" -subj "/CN=connector-runtime" -out "$tmp/server.csr"
printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature\nbasicConstraints=CA:FALSE\n' "$san" > "$tmp/server.ext"
openssl x509 -req -in "$tmp/server.csr" -CA "$out/ca/ca.pem" -CAkey "$out/ca/ca.key" -CAcreateserial -CAserial "$tmp/ca.srl" \
  -sha256 -days 365 -extfile "$tmp/server.ext" -out "$out/runtime/server.pem"
chmod 0644 "$out/ca/ca.pem" "$out/core/ca.pem" "$out/runtime/server.pem"
chmod 0400 "$out/ca/ca.key"
echo "server certificate valid until: $(openssl x509 -in "$out/runtime/server.pem" -noout -enddate | cut -d= -f2)"
echo "names: $san"
echo "next: the runtime user (uid 10001) must be able to read runtime/server.key (e.g. sudo chown 10001 $out/runtime/server.key; chmod 0400), then set the variables in deploy/examples/.env.example."
