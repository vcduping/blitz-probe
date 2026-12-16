FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      curl ca-certificates iproute2 iputils-ping dnsutils procps net-tools \
      tar gzip unzip xz-utils iptables openssh-server openssh-client \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir aiohttp

RUN mkdir -p /opt/bin /app/state /run/sshd

# tailscale
RUN for i in 1 2 3; do \
      curl -sSL --retry 3 --retry-delay 3 -o /tmp/ts.tgz \
        https://pkgs.tailscale.com/stable/tailscale_1.106.6_amd64.tgz && break || sleep 5; \
    done \
    && tar -xzf /tmp/ts.tgz -C /tmp \
    && cp /tmp/tailscale_1.106.6_amd64/tailscale /tmp/tailscale_1.106.6_amd64/tailscaled /opt/bin/ \
    && rm -rf /tmp/ts.tgz /tmp/tailscale_1.106.6_amd64

# easytier
RUN for i in 1 2 3; do \
      curl -sSL --retry 3 --retry-delay 3 -o /tmp/et.zip \
        https://github.com/EasyTier/EasyTier/releases/download/v2.6.4/easytier-linux-x86_64-v2.6.4.zip && break || sleep 5; \
    done \
    && unzip -q /tmp/et.zip -d /tmp/et \
    && cp /tmp/et/easytier-linux-x86_64/easytier-core /tmp/et/easytier-linux-x86_64/easytier-cli /opt/bin/ \
    && rm -rf /tmp/et.zip /tmp/et

# usque
RUN for i in 1 2 3; do \
      curl -sSL --retry 3 --retry-delay 3 -o /tmp/usque.zip \
        https://github.com/Diniboy1123/usque/releases/download/v5.0.0/usque_5.0.0_linux_amd64.zip && break || sleep 5; \
    done \
    && unzip -q /tmp/usque.zip -d /tmp/usq \
    && cp /tmp/usq/usque /opt/bin/ \
    && rm -rf /tmp/usque.zip /tmp/usq

RUN chmod +x /opt/bin/*

WORKDIR /app
COPY app.py /app/app.py
COPY bootstrap.sh /app/bootstrap.sh
RUN chmod +x /app/bootstrap.sh

ENV PORT=8080
EXPOSE 8080
CMD ["/app/bootstrap.sh", "python3", "/app/app.py"]
