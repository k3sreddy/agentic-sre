// Agentic SRE CI pipeline (local-first; no production credentials or remote clusters).
@Library('agentic-sre-shared-library@main') _

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        timeout(time: 45, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '20'))
    }

    parameters {
        booleanParam(name: 'RUN_KIND_INTEGRATION', defaultValue: false, description: 'Run disposable local kind cluster integration tests')
    }

    environment {
        PYTHONDONTWRITEBYTECODE = '1'
        PIP_DISABLE_PIP_VERSION_CHECK = '1'
        AGENTIC_SRE_ENVIRONMENT = 'test'
        AGENTIC_SRE_LOG_LEVEL = 'WARNING'
        IMAGE_TAG = "${env.BUILD_NUMBER ?: 'local'}"
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                sh 'python --version'
            }
        }

        stage('Install dependencies') {
            steps {
                sh 'poetry install --no-interaction --no-ansi'
            }
        }

        stage('Lint and format') {
            steps {
                sh 'poetry run ruff check .'
                sh 'poetry run ruff format --check .'
            }
        }

        stage('Type check') {
            steps {
                sh 'poetry run mypy src'
            }
        }

        stage('Unit and API tests') {
            steps {
                sh 'poetry run pytest tests/unit tests/api tests/security tests/policy tests/execution tests/recovery -q'
            }
        }

        stage('Database integration tests') {
            steps {
                sh 'poetry run pytest tests/integration -q --no-cov'
            }
        }

        stage('SAST (semgrep)') {
            steps {
                sh 'semgrep scan --config p/python --error --metrics=off src'
            }
        }

        stage('Secret scan (gitleaks)') {
            steps {
                sh 'gitleaks detect --no-git --redact --source . --config .gitleaks.toml'
            }
        }

        stage('Dependency scan') {
            steps {
                sh 'poetry export --without-hashes --format=requirements.txt --output /tmp/requirements.txt'
                sh 'poetry run pip-audit --requirement /tmp/requirements.txt'
            }
        }

        stage('Build container image') {
            steps {
                sh 'docker build -t agentic-sre-api:jenkins-${IMAGE_TAG} .'
            }
        }

        stage('Container scan (trivy)') {
            steps {
                sh 'trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --ignorefile .trivyignore agentic-sre-api:jenkins-${IMAGE_TAG}'
            }
        }

        stage('Manifest validation') {
            steps {
                sh 'kubeconform -strict -summary infrastructure/kubernetes/base infrastructure/kubernetes/demo'
                sh 'python scripts/validate_jenkinsfile.py Jenkinsfile'
            }
        }

        stage('Kind integration (optional)') {
            when { expression { return params.RUN_KIND_INTEGRATION } }
            steps {
                sh 'bash scripts/run_kind_demo.sh'
            }
        }

        stage('Archive reports') {
            steps {
                archiveArtifacts artifacts: 'coverage.xml, docs/demo-results.json, sbom/**', allowEmptyArchive: true
            }
        }
    }

    post {
        always {
            cleanWs()
        }
        failure {
            echo 'Pipeline failed — review stage logs and security findings before retry.'
        }
    }
}
