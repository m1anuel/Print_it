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
        dbus \
    && rm -rf /var/lib/apt/lists/*

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
COPY watcher.sh /usr/local/bin/watcher.sh
RUN chmod +x /usr/local/bin/entrypoint.sh /usr/local/bin/watcher.sh

ENV PRINTER_URI=""
ENV PRINTER_MATCH=""
ENV PRINTER_NAME="PrintInbox"
ENV INBOX="/inbox"
ENV POLL_INTERVAL="5"

VOLUME ["/inbox"]

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
