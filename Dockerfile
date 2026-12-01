FROM python:3.12-slim
WORKDIR /app
COPY server.py budget_buddy.html ./
ENV DATA_DIR=/data
CMD ["python", "server.py"]
