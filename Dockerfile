# Imagen de Pawibook para Azure Container Apps.
#   Local:  docker build -t pawibook .
#   Azure:  az acr build -r <registro> -t pawibook:<versión> .   (ver azure/lanzar.ps1)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Lima

# tzdata: sin él la hora del contenedor sería UTC y los cumpleaños/recordatorios saldrían 5 horas antes.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Sin permisos de administrador dentro del contenedor. /datos es donde Azure monta el disco de las fotos.
RUN useradd --create-home --uid 1000 pawibook \
    && mkdir -p /datos/uploads \
    && chown -R pawibook:pawibook /datos /app
USER pawibook

EXPOSE 8000
CMD ["python", "produccion.py"]
