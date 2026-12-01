FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY coldchain/ coldchain/
COPY tests/ tests/
COPY data/ data/
COPY shared/abi/ shared/abi/
CMD ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]
