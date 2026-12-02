# ---------- Stage 1: build dependencies ----------
FROM python:3.12-slim AS builder
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ---------- Stage 2: production image ----------
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY . .
# Not root: the service can write only where it must (the document store), and nothing else in the image.
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin govbid \
    && mkdir -p /app/var/documents && chown -R govbid:govbid /app/var
USER govbid
EXPOSE 8000
# Healthy means the API answers AND its database, pgvector and migrations are in order (see /api/health).
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "govbid.main:app", "--host", "0.0.0.0", "--port", "8000"]
