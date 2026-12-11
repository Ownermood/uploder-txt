#!/usr/bin/env bash
# Start the bot (Termux, Linux or a VPS).
#   ./start.sh          start the bot (installs packages the first time)
#   ./start.sh update   get the latest code and packages, then start
set -e
cd "$(dirname "$0")"

is_termux() { [ -n "$TERMUX_VERSION" ] || [ -d /data/data/com.termux/files/usr ]; }

install_packages() {
  if is_termux; then
    # Tools and libraries Python packages need to build on a phone.
    # Packages that need Rust (like cryptography) are not in requirements.txt.
    # psutil can't be built by pip on Android, so it comes from pkg.
    pkg install -y python git ffmpeg aria2 clang make binutils pkg-config python-psutil
    # aiohttp and its helpers then install as plain Python, nothing to compile.
    export AIOHTTP_NO_EXTENSIONS=1 MULTIDICT_NO_EXTENSIONS=1 YARL_NO_EXTENSIONS=1 \
           FROZENLIST_NO_EXTENSIONS=1 PROPCACHE_NO_EXTENSIONS=1
  fi
  python3 -m pip install -r requirements.txt
}

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example."
  echo "Fill in API_ID, API_HASH and BOT_TOKEN in .env, then run ./start.sh again."
  exit 1
fi

if [ "$1" = "update" ]; then
  git pull --ff-only
  install_packages
elif ! python3 -c "import pyrogram, tgcrypto, aiohttp, pymongo, pypdf, yt_dlp, Crypto" 2>/dev/null; then
  echo "Installing packages (first run)..."
  install_packages
fi

exec python3 modules/main.py
