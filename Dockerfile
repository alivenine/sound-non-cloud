FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir flask "yt-dlp[default,curl-cffi]" mutagen deno
ENV HOME=/tmp
ENV PYTHONUSERBASE=/data/pylib PATH=/data/pylib/bin:$PATH
WORKDIR /app
COPY app.py index.html icon.svg icon.png test_app.py ./
RUN python test_app.py
CMD ["python", "-u", "app.py"]
