FROM python:3.11-slim

LABEL org.opencontainers.image.title="Guardian Measurement Registry"
LABEL org.opencontainers.image.description="Trusted TDX measurement whitelist for Guardian cluster admission"
LABEL org.opencontainers.image.version="1.0.0"

WORKDIR /app

# Copy application and config
COPY app.py .
COPY registry.yaml .

# Install dependencies directly (no requirements.txt)
RUN pip install --no-cache-dir \
    fastapi==0.109.0 \
    "uvicorn[standard]==0.27.0" \
    pydantic==2.5.3 \
    pyyaml==6.0.1 \
    watchdog==4.0.0

# Create non-root user
RUN adduser --disabled-password --gecos "" appuser && \
    chown -R appuser:appuser /app
USER appuser

# Expose port
EXPOSE 9000

# Health check
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:9000/health')"

# Run service
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "9000", "--log-level", "info"]
