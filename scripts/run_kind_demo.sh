#!/usr/bin/env bash
# Create/use an isolated kind cluster, deploy synthetic workloads and the API, and run the demo.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLUSTER="${AGENTIC_SRE_KIND_CLUSTER:-agentic-sre}"
CONTEXT="${AGENTIC_SRE_DEMO_CONTEXT:-kind-agentic-sre}"
NAMESPACE="agentic-sre-demo"
API_IMAGE="agentic-sre-api:local"

if ! kind get clusters | grep -qx "${CLUSTER}"; then
  kind create cluster --name "${CLUSTER}" --wait 90s
fi

load_image() {
  local image="$1"
  local node="${CLUSTER}-control-plane"
  if ! docker image inspect "${image}" >/dev/null 2>&1; then
    docker pull -q "${image}" >/dev/null
  fi
  # ``kind load`` can fail on newer Docker containerd stores; importing the saved
  # archive directly into the kind node is equivalent.
  if ! kind load docker-image "${image}" --name "${CLUSTER}" >/dev/null 2>&1; then
    docker save "${image}" | docker exec -i "${node}" ctr --namespace=k8s.io images import - >/dev/null
  fi
}

load_image "nginxinc/nginx-unprivileged:1.27-alpine"
load_image "busybox:1.36"

kubectl --context "${CONTEXT}" apply -f "${ROOT}/infrastructure/kubernetes/base/namespace.yaml"
kubectl --context "${CONTEXT}" apply -f "${ROOT}/infrastructure/kubernetes/base/rbac.yaml"
kubectl --context "${CONTEXT}" apply -f "${ROOT}/infrastructure/kubernetes/demo/workloads.yaml"
kubectl --context "${CONTEXT}" -n "${NAMESPACE}" rollout status deployment/web --timeout=120s

# Build/load the local API image and deploy it with its PVC-backed SQLite store.
if ! docker image inspect "${API_IMAGE}" >/dev/null 2>&1; then
  docker build -t "${API_IMAGE}" "${ROOT}"
fi
load_image "${API_IMAGE}"
kubectl --context "${CONTEXT}" apply -f "${ROOT}/infrastructure/kubernetes/base/api.yaml"
# Restart even when the manifest is unchanged so a freshly loaded local image and
# ConfigMap edits are actually picked up by the running pod.
kubectl --context "${CONTEXT}" -n agentic-sre-system rollout restart deployment/agentic-sre-api
kubectl --context "${CONTEXT}" -n agentic-sre-system rollout status deployment/agentic-sre-api --timeout=180s
kubectl --context "${CONTEXT}" -n agentic-sre-system exec deploy/agentic-sre-api -- python -c \
  'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/health/ready", timeout=5).read().decode())'

cd "${ROOT}"
AGENTIC_SRE_DEMO_CONTEXT="${CONTEXT}" .venv/bin/python demonstration.py
