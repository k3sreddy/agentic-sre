"""Minimal thread-safe Prometheus-compatible metrics registry.

The platform exposes counters, gauges and summaries in the Prometheus text exposition
format without adding an external dependency. Labels are bounded by callers to avoid
unbounded cardinality.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass
class _MetricFamily:
    name: str
    help_text: str
    kind: str  # counter | gauge | summary
    values: dict[tuple[tuple[str, str], ...], float] = field(default_factory=dict)
    counts: dict[tuple[tuple[str, str], ...], float] = field(default_factory=dict)
    sums: dict[tuple[tuple[str, str], ...], float] = field(default_factory=dict)


def _label_key(labels: dict[str, str] | None) -> tuple[tuple[str, str], ...]:
    if not labels:
        return ()
    return tuple(sorted((str(key), str(value)) for key, value in labels.items()))


def _escape_label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _format_labels(label_key: tuple[tuple[str, str], ...]) -> str:
    if not label_key:
        return ""
    rendered = ",".join(f'{key}="{_escape_label_value(value)}"' for key, value in label_key)
    return "{" + rendered + "}"


class MetricsRegistry:
    """In-process metrics registry with Prometheus text rendering."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._families: dict[str, _MetricFamily] = {}

    def _family(self, name: str, help_text: str, kind: str) -> _MetricFamily:
        family = self._families.get(name)
        if family is None:
            family = _MetricFamily(name=name, help_text=help_text, kind=kind)
            self._families[name] = family
        return family

    def increment(
        self,
        name: str,
        help_text: str = "Counter",
        labels: dict[str, str] | None = None,
        amount: float = 1.0,
    ) -> None:
        key = _label_key(labels)
        with self._lock:
            family = self._family(name, help_text, "counter")
            family.values[key] = family.values.get(key, 0.0) + amount

    def set_gauge(
        self,
        name: str,
        value: float,
        help_text: str = "Gauge",
        labels: dict[str, str] | None = None,
    ) -> None:
        key = _label_key(labels)
        with self._lock:
            family = self._family(name, help_text, "gauge")
            family.values[key] = value

    def observe(
        self,
        name: str,
        value: float,
        help_text: str = "Summary",
        labels: dict[str, str] | None = None,
    ) -> None:
        key = _label_key(labels)
        with self._lock:
            family = self._family(name, help_text, "summary")
            family.counts[key] = family.counts.get(key, 0.0) + 1
            family.sums[key] = family.sums.get(key, 0.0) + value

    def value(self, name: str, labels: dict[str, str] | None = None) -> float:
        """Return the current value for tests and internal checks."""

        key = _label_key(labels)
        with self._lock:
            family = self._families.get(name)
            if family is None:
                return 0.0
            if family.kind == "summary":
                return family.sums.get(key, 0.0)
            return family.values.get(key, 0.0)

    def render(self) -> str:
        """Render metrics in Prometheus text exposition format."""

        lines: list[str] = []
        with self._lock:
            for name in sorted(self._families):
                family = self._families[name]
                lines.append(f"# HELP {name} {family.help_text}")
                lines.append(f"# TYPE {name} {family.kind}")
                if family.kind == "summary":
                    for key, count in family.counts.items():
                        suffix = _format_labels(key)
                        lines.append(f"{name}_count{suffix} {count:g}")
                    for key, total in family.sums.items():
                        suffix = _format_labels(key)
                        lines.append(f"{name}_sum{suffix} {total:g}")
                else:
                    for key, value in family.values.items():
                        suffix = _format_labels(key)
                        lines.append(f"{name}{suffix} {value:g}")
        return "\n".join(lines) + "\n"

    def reset(self) -> None:
        """Clear all metrics (used by tests)."""

        with self._lock:
            self._families.clear()


METRIC_HTTP_REQUESTS = "agentic_sre_http_requests_total"
METRIC_HTTP_DURATION = "agentic_sre_http_request_duration_seconds"
METRIC_AGENT_EXECUTIONS = "agentic_sre_agent_executions_total"
METRIC_LLM_INVOCATIONS = "agentic_sre_llm_invocations_total"
METRIC_LLM_DURATION = "agentic_sre_llm_invocation_duration_seconds"
METRIC_POLICY_EVALUATIONS = "agentic_sre_policy_evaluations_total"
METRIC_APPROVALS = "agentic_sre_approvals_total"
METRIC_EXECUTIONS = "agentic_sre_executions_total"
METRIC_RECOVERY = "agentic_sre_recovery_verifications_total"
METRIC_PROMPT_INJECTIONS = "agentic_sre_prompt_injection_detections_total"
METRIC_AUDIT_CHAIN = "agentic_sre_audit_chain_valid"

_registry = MetricsRegistry()


def get_metrics_registry() -> MetricsRegistry:
    """Return the process-wide metrics registry."""

    return _registry
