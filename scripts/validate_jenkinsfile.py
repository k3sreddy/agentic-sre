#!/usr/bin/env python3
"""Static structural validation for the declarative Jenkinsfile.

Jenkins is not available in the local verification environment, so this script
validates the declarative structure, required stages and balanced delimiters.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REQUIRED_STAGES = (
    "Checkout",
    "Install dependencies",
    "Lint and format",
    "Type check",
    "Unit and API tests",
    "Database integration tests",
    "SAST (semgrep)",
    "Secret scan (gitleaks)",
    "Dependency scan",
    "Build container image",
    "Container scan (trivy)",
    "Manifest validation",
    "Kind integration (optional)",
)

REQUIRED_SNIPPETS = (
    "@Library('agentic-sre-shared-library@main')",
    "pipeline {",
    "agent any",
    "stages {",
    "steps {",
    "post {",
)


def validate(path: Path) -> list[str]:
    errors: list[str] = []
    if not path.exists():
        return [f"missing Jenkinsfile: {path}"]
    text = path.read_text(encoding="utf-8")
    if "\t" in text:
        errors.append("Jenkinsfile must not contain tab indentation")
    if text.count("{") != text.count("}"):
        errors.append(f"unbalanced braces: {text.count('{')} open vs {text.count('}')} close")
    if text.count("(") != text.count(")"):
        errors.append(f"unbalanced parentheses: {text.count('(')} open vs {text.count(')')} close")
    if text.count("'") % 2 != 0:
        errors.append("unbalanced single quotes")
    for snippet in REQUIRED_SNIPPETS:
        if snippet not in text:
            errors.append(f"missing required snippet: {snippet}")
    stages = re.findall(r"stage\('([^']+)'\)", text)
    for stage in REQUIRED_STAGES:
        if stage not in stages:
            errors.append(f"missing required stage: {stage}")
    for forbidden in ("kubectl delete cluster", "rm -rf /", "terraform destroy"):
        if forbidden in text:
            errors.append(f"forbidden destructive command: {forbidden}")
    # Security gates must be blocking. Only the explicit trivy ignorefile may
    # suppress a documented false positive.
    if "|| true" in text:
        errors.append("pipeline must not mask failures with '|| true'")
    if "--exit-code 0" in text:
        errors.append("trivy must use a blocking exit code")
    if "--exit-code 1" not in text:
        errors.append("missing blocking trivy gate (--exit-code 1)")
    shared = Path(path).parent / "jenkins" / "shared-library" / "vars" / "buildAndScanImage.groovy"
    if shared.exists():
        shared_text = shared.read_text(encoding="utf-8")
        if "|| true" in shared_text:
            errors.append(f"{shared.name} must not mask failures with '|| true'")
        if "--exit-code 0" in shared_text:
            errors.append(f"{shared.name} must use a blocking trivy exit code")
    return errors


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else Path("Jenkinsfile")
    errors = validate(target)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"Jenkinsfile validation passed: {target}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entrypoint
    raise SystemExit(main(sys.argv))
