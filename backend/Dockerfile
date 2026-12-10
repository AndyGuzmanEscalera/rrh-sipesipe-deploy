FROM python:3.12-slim
ARG SOURCE_SHA=unprepared
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 RRHH_SOURCE_SHA=$SOURCE_SHA
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt && useradd --create-home rrhh
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini .
USER rrhh
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
