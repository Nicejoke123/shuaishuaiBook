FROM python:3.10-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -i https://mirrors.tencent.com/pypi/simple/
COPY . .
# 构建时间戳：GET /version 可看，用来确认 push 后线上真的换成了新镜像
RUN date -u '+%Y-%m-%d %H:%M UTC' > /app/build-time.txt
ENV PORT=80 PYTHONUNBUFFERED=1
EXPOSE 80
CMD ["python", "server.py"]
