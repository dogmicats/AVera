# Build only the minimal context produced by tools/build_managed_container.py.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp TZ=Asia/Shanghai
COPY requirements.txt /opt/avera-manager/requirements.txt
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg ca-certificates tzdata && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir -r /opt/avera-manager/requirements.txt
COPY boot/ /opt/avera-manager/
RUN pip list --disable-pip-version-check --format=json > /opt/avera-manager/notices/python-packages.json && \
    dpkg-query -W > /opt/avera-manager/notices/system-packages.txt && \
    ffmpeg -version > /opt/avera-manager/notices/ffmpeg-build.txt
RUN install -d -m 0700 -o 65532 -g 65532 /var/lib/avera
COPY --chown=65532:65532 --chmod=0600 fresh.json /var/lib/avera/fresh.json
WORKDIR /opt/avera-manager
USER 65532:65532
LABEL com.centurylinklabs.watchtower.enable="false"
EXPOSE 8780
STOPSIGNAL SIGTERM
ENTRYPOINT ["python", "-I", "-B", "-u", "/opt/avera-manager/boot.py"]
