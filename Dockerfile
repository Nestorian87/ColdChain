FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/coldchain/ src/coldchain/
COPY src/tests/python/ src/tests/python/
COPY data/ data/
COPY shared/abi/ shared/abi/
CMD ["python", "-m", "unittest", "discover", "-s", "src/tests/python", "-v"]
