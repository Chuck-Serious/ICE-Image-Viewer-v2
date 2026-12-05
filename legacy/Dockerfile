# Dockerfile
# Verwenden des offiziellen Python-Image als Basis
FROM python:3.9-slim

# Installieren Sie die benötigten Pakete
RUN apt-get update && apt-get install -y libjpeg-dev zlib1g-dev

# Installieren Sie Flask und exiftool
RUN pip install flask pillow
RUN apt-get install -y libimage-exiftool-perl

# Kopieren Sie die Anwendungsdateien
COPY app.py /app/app.py
COPY templates /app/templates
COPY static /app/static

# Setzen Sie das Arbeitsverzeichnis
WORKDIR /app

# Öffnen Sie den Port 5000
EXPOSE 5000

# Starten Sie die Flask-Anwendung
CMD ["python", "app.py"]

# docker stop image-viewer
# docker rm image-viewer
# docker build -t image-viewer:latest .
# docker run -d -p 5000:5000 --name image-viewer -v /mnt/Daten/Pictures:/app/images image-viewer:latest
# oder 
# docker-compose up -d --build
# docker-compose down

