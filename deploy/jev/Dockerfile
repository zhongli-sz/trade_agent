FROM python:3.11-slim-bookworm
COPY --from=packages / /usr/local/lib/python3.11/site-packages/
ENV HF_HUB_OFFLINE=1 HF_HOME=/tmp/huggingface PYTHONDONTWRITEBYTECODE=1 \
    OMP_NUM_THREADS=4 TOKENIZERS_PARALLELISM=false
WORKDIR /app
COPY server.py checksums.txt .
USER 65532
CMD ["sh", "-c", "cd /model && sha256sum -c /app/checksums.txt && cd /app && exec python -m uvicorn server:app --host 0.0.0.0 --port 8000 --no-access-log"]
