from __future__ import annotations

from agentic_sre.core.metrics import MetricsRegistry, get_metrics_registry


def test_counter_gauge_and_summary_render_in_prometheus_format() -> None:
    registry = MetricsRegistry()
    registry.increment("test_requests_total", "Requests", {"method": "GET", "status": "200"})
    registry.increment("test_requests_total", "Requests", {"method": "GET", "status": "200"}, 2)
    registry.increment("test_requests_total", "Requests", {"method": "POST", "status": "500"})
    registry.set_gauge("test_up", 1)
    registry.observe("test_duration_seconds", 0.25, "Duration", {"path": "/x"})
    registry.observe("test_duration_seconds", 0.75, "Duration", {"path": "/x"})

    rendered = registry.render()
    assert "# HELP test_requests_total Requests" in rendered
    assert "# TYPE test_requests_total counter" in rendered
    assert 'test_requests_total{method="GET",status="200"} 3' in rendered
    assert 'test_requests_total{method="POST",status="500"} 1' in rendered
    assert "# TYPE test_up gauge" in rendered
    assert "test_up 1" in rendered
    assert "# TYPE test_duration_seconds summary" in rendered
    assert 'test_duration_seconds_count{path="/x"} 2' in rendered
    assert 'test_duration_seconds_sum{path="/x"} 1' in rendered
    assert rendered.endswith("\n")


def test_values_are_queryable_and_reset_clears_families() -> None:
    registry = MetricsRegistry()
    assert registry.value("missing") == 0.0
    registry.increment("counter_total", labels={"a": "b"}, amount=4)
    assert registry.value("counter_total", {"a": "b"}) == 4
    registry.observe("summary_seconds", 1.5)
    assert registry.value("summary_seconds") == 1.5
    registry.reset()
    assert registry.value("counter_total", {"a": "b"}) == 0.0
    assert registry.render() == "\n"


def test_process_wide_registry_is_singleton() -> None:
    assert get_metrics_registry() is get_metrics_registry()


def test_label_values_are_escaped_for_prometheus_exposition() -> None:
    registry = MetricsRegistry()
    registry.increment(
        "escape_total",
        "Escape check",
        {"path": '/x"y\\z\nw'},
    )
    rendered = registry.render()
    assert r'escape_total{path="/x\"y\\z\nw"} 1' in rendered
    assert "\nw" not in rendered
