FROM python:3.13-slim

WORKDIR /app

RUN pip install --no-cache-dir requests pillow

COPY latest.py .

CMD ["python", "-u", "latest.py"]
