FROM python:3.12-slim
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*
# O YouTube exige resolver um desafio em JavaScript para liberar os formatos de
# video; sem um runtime JS o yt-dlp so encontra a thumbnail ("No video formats
# found"). Deno e o runtime padrao do yt-dlp; o script solucionador vem do
# extra yt-dlp[default] (pacote yt-dlp-ejs) no requirements.txt.
COPY --from=denoland/deno:bin-2.9.7 /deno /usr/local/bin/deno
WORKDIR /code
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# docker-compose.yml define `command:` por servico (api/worker), o que sempre
# tem prioridade sobre este CMD. Ele so entra em uso em deploys single-container
# (ex: Railway), onde start.sh sobe api+worker juntos no mesmo processo.
RUN chmod +x start.sh
CMD ["sh", "start.sh"]
