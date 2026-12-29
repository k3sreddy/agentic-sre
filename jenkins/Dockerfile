# Local-only Jenkins controller used to execute the Agentic SRE Jenkinsfile.
# It is bound to 127.0.0.1 by docker-compose (profile: jenkins), holds no
# production credentials, and uses the isolated local Docker daemon/kind cluster.
FROM jenkins/jenkins:lts

USER root
ENV DEBIAN_FRONTEND=noninteractive \
    POETRY_HOME=/opt/poetry \
    PATH="/opt/poetry/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq unzip python3 python3-venv python3-pip build-essential \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3 /usr/local/bin/python

# Docker CLI only: talks to the mounted host Docker socket; no daemon inside.
COPY --from=docker:cli /usr/local/bin/docker /usr/local/bin/docker

# Poetry and the export plugin used by the pipeline dependency-scan stage.
RUN curl -sSL https://install.python-poetry.org | python3 - \
    && poetry config virtualenvs.in-project true \
    && poetry self add --no-interaction poetry-plugin-export

# Pinned scanner binaries matching the local verification toolchain.
ARG TARGETARCH
RUN set -eux; \
    case "${TARGETARCH:-amd64}" in \
      arm64) arch=arm64; trivy_arch=ARM64 ;; \
      *) arch=amd64; trivy_arch=64bit ;; \
    esac; \
    curl -sSL "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_${arch}.tar.gz" | tar -xz -C /usr/local/bin gitleaks; \
    curl -sSL "https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-${trivy_arch}.tar.gz" | tar -xz -C /usr/local/bin trivy; \
    curl -sSL "https://github.com/yannh/kubeconform/releases/download/v0.8.0/kubeconform-linux-${arch}.tar.gz" | tar -xz -C /usr/local/bin kubeconform; \
    chmod +x /usr/local/bin/gitleaks /usr/local/bin/trivy /usr/local/bin/kubeconform

# semgrep and pip-audit for the pipeline security stages.
RUN pip3 install --break-system-packages --no-cache-dir semgrep pip-audit

# Pipeline plugins: declarative pipeline, git SCM, JCasC, job creation and the
# timestamps/workspace-cleanup steps used by the Jenkinsfile.
RUN jenkins-plugin-cli --plugins \
      "workflow-aggregator git pipeline-model-definition configuration-as-code job-dsl timestamper ws-cleanup"

# Shared library source is snapshot into a local git repo for @Library resolution.
COPY shared-library /opt/shared-library
RUN cd /opt/shared-library \
    && git init -b main \
    && git config user.email ci@agentic-sre.local \
    && git config user.name "Agentic SRE CI" \
    && git add -A \
    && git commit -m "shared library snapshot" \
    && chown -R jenkins:jenkins /opt/shared-library

COPY casc.yaml /usr/share/jenkins/ref/casc.yaml
ENV CASC_JENKINS_CONFIG=/usr/share/jenkins/ref/casc.yaml \
    # Local-only sandbox: allow file:// SCM checkouts of the mounted checkout and
    # the snapshot of the shared library baked into this image.
    JAVA_OPTS="-Dhudson.plugins.git.GitSCM.ALLOW_LOCAL_CHECKOUT=true"

USER jenkins
