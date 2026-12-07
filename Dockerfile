FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install ".[anthropic,mcp]" && useradd --create-home parallax
USER parallax
WORKDIR /home/parallax
VOLUME ["/home/parallax/data"]
ENV PARALLAX_CACHE=/home/parallax/data/cache
EXPOSE 8765
CMD ["parallax", "serve", "--host", "0.0.0.0", "--db", "/home/parallax/data/parallax.db"]
