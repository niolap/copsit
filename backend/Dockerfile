# Multi-stage build for production optimization
FROM python:3.11-slim as builder

# Install build dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    && rm -rf /var/lib/apt/lists/*

# Create and activate virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy requirements and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Production stage
FROM python:3.11-slim

# Install runtime dependencies
RUN apt-get update && apt-get install -y \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN useradd --create-home --shell /bin/bash copsit

# Copy virtual environment from builder stage
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Embeddings disabled - no ChromaDB configuration needed

# Set working directory
WORKDIR /app

# Copy application code
COPY --chown=copsit:copsit . .

# Create entrypoint script to handle permissions
RUN echo '#!/bin/bash\n\
set -e\n\
\n\
echo "=== PERMISSION FIXING SCRIPT ==="\n\
echo "Running as UID: $(id -u), GID: $(id -g)"\n\
\n\
# Embeddings functionality removed\n\
echo "Embeddings disabled - no permission fixes needed"\n\
\n\
echo "=== STARTING APPLICATION ==="\n\
\n\
# Run as copsit user if not root\n\
if [ "$(id -u)" = "0" ]; then\n\
    echo "Running as root, switching to copsit user"\n\
    exec gosu copsit "$@"\n\
else\n\
    echo "Running as non-root user: $(id -u)"\n\
    exec "$@"\n\
fi' > /app/docker-entrypoint.sh && chmod +x /app/docker-entrypoint.sh

# Install gosu for user switching
RUN apt-get update && apt-get install -y gosu && rm -rf /var/lib/apt/lists/*

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Set entrypoint
ENTRYPOINT ["/app/docker-entrypoint.sh"]

# Run application
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]