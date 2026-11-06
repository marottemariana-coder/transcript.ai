FROM python:3.12-slim
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /code
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# docker-compose.yml define `command:` por servico (api/worker), o que sempre
# tem prioridade sobre este CMD. Ele so entra em uso em deploys single-container
# (ex: Railway), onde start.sh sobe api+worker juntos no mesmo processo.
RUN chmod +x start.sh
CMD ["sh", "start.sh"]
