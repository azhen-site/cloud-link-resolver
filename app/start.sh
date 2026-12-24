#!/bin/sh
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8899}"
HOST="${HOST:-127.0.0.1}"
echo "云链解析启动: http://${HOST}:${PORT}"
exec python3 server.py
