FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        cups \
        cups-client \
        cups-filters \
        cups-ipp-utils \
        ghostscript \
        poppler-utils \
        avahi-daemon \
        avahi-utils \
        dbus \
        libnss-mdns \
        mosquitto-clients \
        python3 \
        python3-pil \
    && rm -rf /var/lib/apt/lists/* \
    && sed -i 's/^hosts:.*/hosts: files mdns4_minimal [NOTFOUND=return] dns/' /etc/nsswitch.conf

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
COPY watcher.sh /usr/local/bin/watcher.sh
COPY webui.py /usr/local/bin/webui.py
COPY icon.svg /usr/local/bin/icon.svg
RUN chmod +x /usr/local/bin/entrypoint.sh /usr/local/bin/watcher.sh

ENV PRINTER_NAME="PrintInbox"
ENV INBOX="/inbox"
ENV POLL_INTERVAL="5"
ENV WEBUI_PORT="8080"
ENV PRINT_TIMEOUT="600"
ENV MQTT_HOST=""
ENV MQTT_PORT="1883"
ENV MQTT_USERNAME=""
ENV MQTT_TOPIC="print_it/status"
ENV MQTT_PREVIEW_TOPIC="print_it/preview"
ENV MQTT_DISCOVERY_PREFIX="homeassistant"
ENV PRINTED_RETENTION_DAYS="7"
ENV APP_VERSION="1.5.0"

VOLUME ["/inbox"]

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
