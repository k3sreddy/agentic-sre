# Local-only Terraform bootstrap for the isolated kind cluster.
# It owns the two namespaces and their restricted Pod Security labels;
# workloads and RBAC are applied from infrastructure/kubernetes (or Helm).
# Existing clusters can adopt them with:
#   terraform import kubernetes_namespace_v1.system agentic-sre-system
#   terraform import kubernetes_namespace_v1.demo   agentic-sre-demo

locals {
  namespace_labels = {
    "app.kubernetes.io/part-of"                  = "agentic-sre"
    "pod-security.kubernetes.io/enforce"         = "restricted"
    "pod-security.kubernetes.io/enforce-version" = "latest"
    "pod-security.kubernetes.io/audit"           = "restricted"
    "pod-security.kubernetes.io/warn"            = "restricted"
  }
}

resource "kubernetes_namespace_v1" "system" {
  metadata {
    name   = var.system_namespace
    labels = local.namespace_labels
  }

  lifecycle {
    ignore_changes = [metadata[0].labels["kubernetes.io/metadata.name"]]
  }
}

resource "kubernetes_namespace_v1" "demo" {
  metadata {
    name   = var.demo_namespace
    labels = local.namespace_labels
  }

  lifecycle {
    ignore_changes = [metadata[0].labels["kubernetes.io/metadata.name"]]
  }
}
