FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# /state and /peer belong to the portal's user, so the named volumes Compose mounts there do too.
# contract-control is the one program the agent's exec transport may run (contract/README.md).
RUN mkdir /state /peer && chown 10001:10001 /state /peer \
 && printf '#!/bin/sh\nexec python /app/contract_kit/exec_control.py "$@"\n' > /usr/local/bin/contract-control \
 && chmod 755 /usr/local/bin/contract-control
COPY contract_kit/ ./contract_kit/
COPY net.py portal.py worker.py console.py console.html demo.py verify.py ./
USER 10001:10001
CMD ["python", "portal.py"]
