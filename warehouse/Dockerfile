FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN mkdir /state /adapter-identity && chown 10001:10001 /state /adapter-identity
COPY service.py components.py traffic.py console.py console.html demo.py verify.py ./
USER 10001:10001
CMD ["python", "service.py"]
