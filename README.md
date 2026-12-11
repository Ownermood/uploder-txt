<h1 align="center">
  ✨ Golden Eagle Bot 🦅 ✨
</h1>

<p align="center">
  <img src="https://readme-typing-svg.herokuapp.com?font=Fira+Code&size=18&pause=1000&color=00F7FF&center=true&vCenter=true&width=435&lines=Welcome+to+DRM+Bot+by+@nikhil.saini.khe" alt="Typing SVG" />
</p>

---

> 🔐 **Note:** CP DRM supported — Minimum quality **360p**  
> 🚫 **Do not remove the credit tag**

---

## 📜 Commands

| Command | Description |
|---------|-------------|
| `/start` | Start the bot |
| `/stop`  | Stop the bot |
| `/help`  | Show help message |

---

## 📱 Run on Termux (phone)

```bash
pkg update -y && pkg install -y git
git clone https://github.com/Ownermood/uploder-txt && cd uploder-txt
cp .env.example .env && nano .env      # fill API_ID, API_HASH, BOT_TOKEN (MONGO_URL optional)
./start.sh                             # first run installs everything, then starts the bot
```

`./start.sh` installs the phone packages with `pkg` (python, ffmpeg, aria2, clang, python-psutil) and the rest with pip. Nothing in requirements.txt needs Rust.

- Only `API_ID`, `API_HASH`, `BOT_TOKEN` are required. If one is missing or wrong, the bot prints exactly which one and stops.
- No `MONGO_URL`? The bot saves users and settings in `local_bot_db.json` on the phone.
- On a phone, set `DOWNLOAD_WORKERS=8` and `MAX_CONCURRENT_JOBS=2` in `.env` so it doesn't overheat or run out of memory.
- DRM videos also need `mp4decrypt` (Bento4) on PATH; everything else works without it.
- Update later: `./start.sh update` (gets the latest code and packages, then starts the bot).

---

## 🗂️ Project layout

```
modules/        bot code (start: modules/main.py)
  main.py         commands and buttons
  drm_handler.py  TXT upload flow (links, captions, topics)
  saini.py        download, watermark and upload helpers
  topic_handler.py  forum topics in groups
  origin_*.py     Origin / Graphy login and batches
  settings_menu.py, ui.py, globals.py, vars.py  settings, UI, config
assets/         vidwater.ttf (watermark font)
tests/          checks for TXT parsing and captions
app.py          small health page for Docker / Render
db.py           MongoDB (or local_bot_db.json when MONGO_URL is empty)
start.sh        start or update the bot
requirements.txt  Python packages
```

Before you push a change, run:

```bash
python3 -m compileall -q modules app.py db.py tests && python3 -m unittest discover -s tests
```

GitHub runs the same checks on every push.

---

## 🚀 Deployment Process

🎬 **Watch Full Deployment Tutorial:**  
[![YouTube Video](https://img.shields.io/badge/Watch%20on-YouTube-red?style=for-the-badge&logo=youtube)](https://youtu.be/PYDtSTM6w44?si=noKPl7o4iU9SR_TO)

### Step-by-Step:
1. **Fork** the Repository  
2. **Set environment variables** — copy `.env.example` to `.env` (or set them on your host). Only `API_ID`, `API_HASH`, `BOT_TOKEN` are required.  
3. **Edit `README.md`** — Change the deploy button links to point to your own fork  
4. Choose any platform and **Deploy** directly using the buttons below:

---

## 📦 Deploy via Buttons

[![Deploy to Render](https://img.shields.io/badge/Deploy%20to-Render-blue?style=for-the-badge&logo=render)](https://render.com/deploy)  
[![Deploy to Heroku](https://img.shields.io/badge/Deploy%20to-Heroku-purple?style=for-the-badge&logo=heroku)](https://www.heroku.com/deploy?template=https://github.com/weed50gm/uploader-testing)  
[![Deploy to Koyeb](https://img.shields.io/badge/Deploy%20to-Koyeb-black?style=for-the-badge&logo=koyeb)](https://app.koyeb.com/deploy?name=saini-txt-direct&repository=nikhilsainiop%2FSaini-txt-direct&branch=main&instance_type=free&instances_min=0)

---

