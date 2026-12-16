FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

COPY packages/authz /packages/authz
RUN pip install --no-cache-dir /packages/authz

COPY packages/assistant-query /packages/assistant-query
RUN pip install --no-cache-dir /packages/assistant-query

COPY budget-api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY budget-api .

EXPOSE 8007

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8007"]
