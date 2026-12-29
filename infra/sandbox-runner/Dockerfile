FROM docker:29-cli AS docker
FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir "fastapi>=0.115" "uvicorn>=0.30"
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker
COPY runner ./runner
EXPOSE 8200
CMD ["uvicorn", "runner.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8200"]
