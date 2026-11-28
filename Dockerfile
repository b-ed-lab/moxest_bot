FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DB_PATH=/app/data/bot.sqlite3

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./

VOLUME ["/app/data"]
CMD ["python", "userbot.py"]
