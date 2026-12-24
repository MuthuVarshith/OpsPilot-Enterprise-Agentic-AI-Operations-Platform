FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir "fastapi>=0.115" "uvicorn>=0.30"
COPY demolab ./demolab
RUN useradd --system lab
USER lab
EXPOSE 8100
CMD ["uvicorn", "demolab.main:app", "--host", "0.0.0.0", "--port", "8100"]
