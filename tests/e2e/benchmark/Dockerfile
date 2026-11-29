FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY benchmark.py benchmark_model_armor.py prompts.json /app/

CMD ["python", "-u", "benchmark.py"]
