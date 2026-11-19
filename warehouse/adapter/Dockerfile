# The lab's agent-contract adapter (3.2.0), from the agent's adapter template: the vendored
# contract_kit (SOURCE.json) and adapter.py. contract-control is the one program the agent's exec
# transport may run in this container.
FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /adapter
RUN mkdir /state /identity && chown 10001:10001 /state /identity \
 && printf '#!/bin/sh\nexec python /adapter/contract_kit/exec_control.py "$@"\n' > /usr/local/bin/contract-control \
 && chmod 755 /usr/local/bin/contract-control
COPY contract_kit/ ./contract_kit/
COPY adapter.py ./
USER 10001:10001
CMD ["python", "adapter.py"]
