FROM python:3.12-slim

# iperf3 = throughput server for criteria #5/#6 · iputils-ping = walk test #8
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends iperf3 iputils-ping \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY agent ./agent
COPY projects ./projects

ENV POC_DATA=/data POC_PROJECTS=/srv/projects PYTHONUNBUFFERED=1
EXPOSE 8080 5201
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8080/api/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
