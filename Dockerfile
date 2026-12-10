FROM python:3.12-slim

# Pas de .pyc, logs affichés tout de suite
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MIAMZY_DB=/data/miamzy.db

WORKDIR /app

# Dépendances d'abord : cette couche reste en cache tant que requirements.txt ne change pas
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tests ./tests
COPY scripts ./scripts
COPY pytest.ini docker-entrypoint.sh ./
RUN chmod +x docker-entrypoint.sh && mkdir -p /data

EXPOSE 8000
ENTRYPOINT ["./docker-entrypoint.sh"]
# 1 seul worker : les compteurs de limite de débit sont en mémoire du processus (voir DECISIONS.md, étape 6)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
