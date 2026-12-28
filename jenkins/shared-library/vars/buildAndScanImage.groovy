// Build the container image, generate an SBOM and run the blocking vulnerability scan.
def call(Map config = [:]) {
    def image = config.get('image', 'agentic-sre-api:ci')
    sh "docker build -t ${image} ."
    sh "trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --ignorefile .trivyignore ${image}"
    sh "command -v syft >/dev/null || (echo 'syft is required to generate the SBOM' >&2; exit 1)"
    sh "mkdir -p sbom && syft ${image} -o spdx-json=sbom/image.spdx.json"
}
