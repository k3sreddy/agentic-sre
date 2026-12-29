{{/* Common labels applied to every chart resource. */}}
{{- define "agentic-sre.labels" -}}
app.kubernetes.io/name: agentic-sre
app.kubernetes.io/part-of: agentic-sre
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/instance: {{ .Release.Name }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end -}}

{{/* Namespace helper with local default when the caller leaves it unset. */}}
{{- define "agentic-sre.systemNamespace" -}}
{{- default "agentic-sre-system" .Values.namespaces.system -}}
{{- end -}}

{{- define "agentic-sre.demoNamespace" -}}
{{- default "agentic-sre-demo" .Values.namespaces.demo -}}
{{- end -}}

{{/* Pod security-context labels for both namespaces. */}}
{{- define "agentic-sre.namespaceLabels" -}}
app.kubernetes.io/part-of: agentic-sre
pod-security.kubernetes.io/enforce: restricted
pod-security.kubernetes.io/enforce-version: latest
pod-security.kubernetes.io/audit: restricted
pod-security.kubernetes.io/warn: restricted
{{- end -}}
