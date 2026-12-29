variable "kube_context" {
  description = "Kubeconfig context to target. Must be the local kind context."
  type        = string
  default     = "kind-agentic-sre"

  validation {
    condition     = var.kube_context == "kind-agentic-sre"
    error_message = "This local-only module may only target the kind-agentic-sre context."
  }
}

variable "kubeconfig_path" {
  description = "Path to kubeconfig. Defaults to KUBECONFIG or ~/.kube/config when null."
  type        = string
  default     = null
}

variable "system_namespace" {
  description = "Control-plane namespace."
  type        = string
  default     = "agentic-sre-system"

  validation {
    condition     = var.system_namespace == "agentic-sre-system"
    error_message = "system_namespace is fixed to agentic-sre-system for the local demo."
  }
}

variable "demo_namespace" {
  description = "Namespace containing the synthetic remediation workloads."
  type        = string
  default     = "agentic-sre-demo"

  validation {
    condition     = var.demo_namespace == "agentic-sre-demo"
    error_message = "demo_namespace is fixed to agentic-sre-demo for the local demo."
  }
}
