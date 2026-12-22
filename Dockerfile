FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir flask "yt-dlp[default,curl-cffi]" mutagen deno
ENV HOME=/tmp
WORKDIR /app
COPY app.py index.html test_app.py ./
RUN python test_app.py
CMD ["python", "-u", "app.py"]
