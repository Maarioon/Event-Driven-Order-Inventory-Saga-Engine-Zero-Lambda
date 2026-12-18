FROM python:3.12-slim
RUN useradd -r -u 10001 app
WORKDIR /app
COPY saga ./saga
USER 10001
CMD ["python", "-m", "saga.engine"]
