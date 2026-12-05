FROM python:3.11.11-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir numpy==2.2.6
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONHASHSEED=0 PYTHONPATH=/app/src
ENTRYPOINT ["sh", "-c", "python -m portfolio --prices data/sample/prices.csv --clients data/sample/clients.csv \"$@\" && python -m portfolio.verify", "--"]
CMD []
