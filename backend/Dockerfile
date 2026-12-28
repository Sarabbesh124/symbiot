FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock.txt .
RUN pip install --no-cache-dir -r requirements.lock.txt
RUN useradd --create-home symbiot && mkdir /data && chown symbiot:symbiot /data
COPY --chown=symbiot:symbiot app ./app
COPY --chown=symbiot:symbiot run.py .
COPY --chown=symbiot:symbiot alembic.ini .
COPY --chown=symbiot:symbiot migrations ./migrations
USER symbiot
ENV SYMBIOT_LOCAL_DATABASE_URL=sqlite+aiosqlite:////data/symbiot.db
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["python", "run.py"]
