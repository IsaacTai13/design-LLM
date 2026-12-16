# Container image for the conversation service (used later on AWS Fargate).
# linux/amd64 because Fargate in class runs on x86, even if you build on a Mac.
FROM --platform=linux/amd64 python:3.12-slim

WORKDIR /srv

# Install packages first, so Docker can cache this layer between code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 8001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
