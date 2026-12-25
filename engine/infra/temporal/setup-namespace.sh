#!/bin/sh
# One-shot: the namespace `factory`, which the server does not create by itself. Idempotent. How long it keeps closed
# history (engine.toml retention_days) and the engine's search attributes are set by the engine's worker when it
# starts (ops.ensure_namespace), the one owner of both. Env (compose): TEMPORAL_ADDRESS.
set -eu
: "${TEMPORAL_ADDRESS:=temporal:7233}"
NS=factory

attempt=0
until temporal operator cluster health --address "${TEMPORAL_ADDRESS}" >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  [ "${attempt}" -lt 30 ] || { echo "temporal-setup: server never became healthy"; exit 1; }
  sleep 3
done
if ! temporal operator namespace describe --namespace "${NS}" --address "${TEMPORAL_ADDRESS}" >/dev/null 2>&1; then
  temporal operator namespace create --namespace "${NS}" --description "Solo engine" --address "${TEMPORAL_ADDRESS}"
fi
# A namespace just created takes a moment to be visible to the search-attribute API the worker uses.
attempt=0
until temporal operator search-attribute list --namespace "${NS}" --address "${TEMPORAL_ADDRESS}" >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  [ "${attempt}" -lt 30 ] || { echo "temporal-setup: namespace ${NS} never became visible"; exit 1; }
  sleep 2
done
echo "temporal-setup: done"
