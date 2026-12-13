FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --uid 1000 --create-home app \
 && install -d -o 1000 -g 1000 -m 700 /state
COPY reminders_sync ./reminders_sync
USER 1000
ENV PYTHONUNBUFFERED=1 STATE_DIR=/state
VOLUME /state
# Healthy while passes keep finishing (a pass writes the heartbeat).
HEALTHCHECK --interval=2m --start-period=5m CMD python -c "import os,sys,time; sys.exit(time.time()-os.path.getmtime('/state/heartbeat') > 900)"
ENTRYPOINT ["python", "-m", "reminders_sync"]
CMD ["run"]
