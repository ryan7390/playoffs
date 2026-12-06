FROM python:3.12-slim
WORKDIR /app
COPY index.html server.py ./
COPY fonts ./fonts
COPY vendor ./vendor
COPY scripts/sync_espn.py ./scripts/sync_espn.py
ENV PYTHONUNBUFFERED=1 PORT=8080
RUN useradd --system --uid 10001 appuser
USER 10001
EXPOSE 8080
CMD ["python", "server.py"]
