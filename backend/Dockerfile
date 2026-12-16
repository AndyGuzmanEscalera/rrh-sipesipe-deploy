FROM dart:3.4.4 AS attendance-pdf
WORKDIR /renderer
COPY app/exports/renderer/pubspec.* ./
RUN dart pub get --enforce-lockfile
COPY app/exports/renderer/*.dart ./
RUN dart compile exe render.dart -o /rrhh-attendance-pdf

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt && useradd --uid 1000 --create-home rrhh
COPY app ./app
COPY --from=attendance-pdf /rrhh-attendance-pdf /usr/local/bin/rrhh-attendance-pdf
COPY alembic ./alembic
COPY alembic.ini .
# Host umask (p. ej. 600 en archivos promovidos) no debe impedir lectura como rrhh (UID 1000).
RUN chown -R rrhh:rrhh /app /usr/local/bin/rrhh-attendance-pdf \
    && chmod -R a+rX /app \
    && chmod a+rx /usr/local/bin/rrhh-attendance-pdf
USER rrhh
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
