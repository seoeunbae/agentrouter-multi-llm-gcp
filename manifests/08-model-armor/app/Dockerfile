FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY ext_proc.proto server.py /app/
RUN python3 -m grpc_tools.protoc \
    -I/app \
    --python_out=/app \
    --grpc_python_out=/app \
    /app/ext_proc.proto \
    && useradd --create-home --uid 1000 appuser \
    && chown -R appuser:appuser /app

USER 1000
EXPOSE 9002

ENTRYPOINT ["python3", "/app/server.py"]
