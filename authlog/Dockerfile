FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY bastion.py verify.py ./
USER 10001:10001
CMD ["python", "bastion.py", "serve"]
