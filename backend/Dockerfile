FROM python:3.12-slim AS build
RUN pip install --no-cache-dir "uv>=0.9,<1"
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 VIRTUAL_ENV=/venv
WORKDIR /app
RUN uv venv /venv
COPY requirements.lock .
RUN uv pip install --no-cache -r requirements.lock
# Local embeddings need PyTorch. The CPU build is about 200 MB, the default one with CUDA several GB.
ARG INSTALL_EMBEDDINGS=true
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
RUN if [ "$INSTALL_EMBEDDINGS" = "true" ]; then \
      uv pip install --no-cache --index-url "$TORCH_INDEX" "torch==2.*" && \
      uv pip install --no-cache -c requirements.lock "sentence-transformers>=6,<7"; \
    fi

FROM python:3.12-slim
WORKDIR /app
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 HF_HOME=/models
RUN useradd --system --home-dir /app opspilot && mkdir /models && chown opspilot /models
COPY --from=build /venv /venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY seed ./seed
COPY app ./app
USER opspilot
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=60s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=4)"
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
