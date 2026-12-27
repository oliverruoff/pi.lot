ARG BASE=pilot:latest
FROM ${BASE}
ENV PILOT_COMPANION_BIND=0.0.0.0
COPY companion/requirements.txt /app/companion/
RUN pip install -r /app/companion/requirements.txt \
    && python -m playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*
COPY companion /app/companion
COPY companion/pilot-companion.ts /root/.pi/agent/extensions/
VOLUME ["/var/lib/pilot-keys"]
RUN cat /app/companion/browser-guide.md >> /root/.pi/agent/AGENTS.md \
    && cat /app/companion/browser-guide.md >> /root/.pi/agent/skills/browser-control/SKILL.md
