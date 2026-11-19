# Optional pre-built sandbox image with common Python test tooling.
# Build: docker build -t autofix-sandbox-python sandbox/
# Use:   SANDBOX_IMAGE_PYTHON=autofix-sandbox-python
FROM python:3.12-slim
RUN pip install --no-cache-dir pytest pytest-asyncio pytest-cov \
 && useradd --uid 65534 --no-create-home --shell /usr/sbin/nologin sandbox 2>/dev/null || true
WORKDIR /workspace
