provider "kubernetes" {
  # Local kind context only. Never point this at a remote cluster.
  config_path    = var.kubeconfig_path != null ? var.kubeconfig_path : pathexpand("~/.kube/config")
  config_context = var.kube_context
}
