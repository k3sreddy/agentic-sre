// Reusable Python quality gate for Agentic SRE pipelines.
def call(Map config = [:]) {
    def includeTests = config.get('includeTests', true)
    sh 'poetry install --no-interaction --no-ansi'
    sh 'poetry run ruff check .'
    sh 'poetry run ruff format --check .'
    sh 'poetry run mypy src'
    if (includeTests) {
        sh 'poetry run pytest -q'
    }
}
