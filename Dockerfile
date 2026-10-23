FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY fixtures fixtures
COPY docs docs
COPY .env.example .env.example
RUN mkdir -p data logs
ENV PYTHONUNBUFFERED=1 HOST=127.0.0.1 PORT=8000
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
