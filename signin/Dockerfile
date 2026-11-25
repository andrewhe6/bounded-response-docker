FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# /state belongs to the app's user, so the named volume Compose mounts there does too.
RUN mkdir /state && chown 10001:10001 /state
COPY contract_kit/ ./contract_kit/
COPY signin.py verify.py ./
USER 10001:10001
CMD ["python", "signin.py", "serve"]
