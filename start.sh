#!/usr/bin/env bash
# Start the bot (Termux, Linux or a VPS).
#   ./start.sh          start the bot
#   ./start.sh update   get the latest code and packages, then start
set -e
cd "$(dirname "$0")"

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example."
  echo "Fill in API_ID, API_HASH and BOT_TOKEN in .env, then run ./start.sh again."
  exit 1
fi

if [ "$1" = "update" ]; then
  git pull --ff-only
  python3 -m pip install -r requirements.txt
fi

exec python3 modules/main.py
