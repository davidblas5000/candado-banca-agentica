FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY agente ./agente
COPY candado ./candado
COPY belo_sim ./belo_sim
COPY webapp ./webapp
COPY scenario.py rules.demo.json ./
ENV HOST=0.0.0.0 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER nobody
CMD ["python", "-m", "webapp"]
