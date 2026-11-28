FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UT_DB=/data/ut_ledger.db
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[api]" && mkdir /data

VOLUME /data
EXPOSE 8000
# set UT_ADMIN_KEY at run time; the service warns if it falls back to the development default
CMD ["ut-ledger", "--host", "0.0.0.0", "--port", "8000"]
