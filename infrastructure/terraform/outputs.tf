output "system_namespace" {
  description = "Platform control-plane namespace."
  value       = kubernetes_namespace_v1.system.metadata[0].name
}

output "demo_namespace" {
  description = "Synthetic workload namespace targeted by the allowlisted executor."
  value       = kubernetes_namespace_v1.demo.metadata[0].name
}
