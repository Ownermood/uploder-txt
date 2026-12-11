import re
import os
import shutil
import requests
import subprocess
import asyncio
import yt_dlp
import compat  # noqa: F401  (pyrofork listen/ask shim)
from pyrogram import Client
from pyrogram.types import Message
from pyrogram.errors import FloodWait
from vars import CREDIT, cookies_file_path
import globals
from utils import shell_safe_url, shell_safe_name

#==============================================================================================================================

async def cookies_handler(client: Client, m: Message):
    editable = await m.reply_text(
        "**Please upload the YouTube Cookies file (.txt format).**",
        quote=True
    )

    try:
        # Wait for the user to send the cookies file
        try:
            input_message: Message = await client.listen(m.chat.id, timeout=120)
        except asyncio.TimeoutError:
            await editable.edit_text("⌛ No file received. Send /cookies again when ready.")
            return

        # Validate the uploaded file
        if not input_message.document or not (input_message.document.file_name or "").lower().endswith(".txt"):
            await m.reply_text("Invalid file type. Please upload a .txt file.")
            return

        # Download the cookies file
        downloaded_path = await input_message.download()

        # Read the content of the uploaded file
        with open(downloaded_path, "r", encoding="utf-8", errors="replace") as uploaded_file:
            cookies_content = uploaded_file.read()
        try:
            os.remove(downloaded_path)
        except OSError:
            pass

        # Replace the content of the target cookies file
        with open(cookies_file_path, "w") as target_file:
            target_file.write(cookies_content)

        await editable.delete()
        await input_message.delete()
        await m.reply_text(
            "✅ Cookies updated successfully.\n📂 Saved in `youtube_cookies.txt`."
        )

    except Exception as e:
        await m.reply_text(f"__**Failed Reason**__\n<blockquote>{str(e)}</blockquote>")
        
#==============================================================================================================================
async def getcookies_handler(client: Client, m: Message):
    try:
        # Send the cookies file to the user
        await client.send_document(
            chat_id=m.chat.id,
            document=cookies_file_path,
            caption="Here is the `youtube_cookies.txt` file."
        )
    except Exception as e:
        await m.reply_text(f"⚠️ An error occurred: {str(e)}")     

#==========================================================================================================================================================================================
async def ytm_handler(bot: Client, m: Message):
    user_id = m.from_user.id if m.from_user else m.chat.id
    editable = await m.reply_text("**Input Type**\n\n<blockquote><b>01 •Send me the .txt file containing YouTube links\n02 •Send Single link or Set of YouTube multiple links</b></blockquote>")
    try:
        input: Message = await bot.listen(editable.chat.id, timeout=120)
    except asyncio.TimeoutError:
        await editable.edit_text("⌛ Nothing received. Send /ytm again when ready.")
        return
    globals.start_task(user_id)
    if input.document and (input.document.file_name or "").lower().endswith(".txt"):
        x = await input.download()
        file_name, ext = os.path.splitext(os.path.basename(x))
        playlist_name = file_name.replace('_', ' ')
        try:
            with open(x, "r") as f:
                content = f.read()
            content = content.split("\n")
            links = []
            for i in content:
                if "://" in i:
                    links.append(i.split("://", 1))
            os.remove(x)
        except Exception:
             await m.reply_text("**Invalid file input.**")
             if os.path.exists(x):
                 os.remove(x)
             globals.finish_task(user_id)
             return

        await editable.edit(f"**•ᴛᴏᴛᴀʟ 🔗 ʟɪɴᴋs ғᴏᴜɴᴅ ᴀʀᴇ --__{len(links)}__--\n•sᴇɴᴅ ғʀᴏᴍ ᴡʜᴇʀᴇ ʏᴏᴜ ᴡᴀɴᴛ ᴛᴏ ᴅᴏᴡɴʟᴏᴀᴅ...")
        try:
            input0: Message = await bot.listen(editable.chat.id, timeout=20)
            raw_text = (input0.text or "1").strip()
            await input0.delete(True)
        except asyncio.TimeoutError:
            raw_text = '1'
        
        await editable.delete()
        if not raw_text.isdigit() or not (1 <= int(raw_text) <= max(1, len(links))):
            raw_text = '1'
        arg = int(raw_text)
        count = int(raw_text)
        try:
            if raw_text == "1":
                playlist_message = await m.reply_text(f"<blockquote><b>⏯️Playlist : {playlist_name}</b></blockquote>")
                await bot.pin_chat_message(m.chat.id, playlist_message.id)
                message_id = playlist_message.id
                pinning_message_id = message_id + 1
                await bot.delete_messages(m.chat.id, pinning_message_id)
        except Exception:
            pass
    
    elif input.text:
        content = input.text.strip()
        content = content.split("\n")
        links = []
        for i in content:
            if "://" in i:
                links.append(i.split("://", 1))
        count = 1
        arg = 1
        await editable.delete()
        await input.delete(True)
    else:
        await m.reply_text("**Invalid input. Send either a .txt file or YouTube links set**")
        globals.finish_task(user_id)
        return
 
    try:
        ck_arg = f'--cookies "{cookies_file_path}"' if cookies_file_path and os.path.isfile(cookies_file_path) and os.path.getsize(cookies_file_path) > 0 else ""
        aria_arg = '--external-downloader aria2c --downloader-args "aria2c: -x 16 -j 16 -k 1M -s 16"' if shutil.which("aria2c") else ""
        for i in range(arg-1, len(links)):  # Iterate over each link
            if globals.is_cancel_requested(user_id):
                await m.reply_text("🚦**STOPPED**🚦")
                globals.finish_task(user_id)
                
                return
            Vxy = links[i][1].replace("www.youtube-nocookie.com/embed/", "youtu.be/").replace("www.youtube.com/embed/", "youtu.be/").replace("youtube.com/embed/", "youtu.be/")
            url = "https://" + Vxy
            audio_title = "YouTube Audio"
            try:
                oembed_url = f"https://www.youtube.com/oembed?url={url}&format=json"
                response = await asyncio.to_thread(requests.get, oembed_url, timeout=10)
                if response.status_code == 200:
                    audio_title = response.json().get('title', 'YouTube Audio')
            except Exception:
                pass
            audio_title = shell_safe_name(audio_title.replace("_", " ").replace("/", " ").replace("\\", " ").replace(":", " ").replace('"', "")) or "YouTube Audio"
            url = shell_safe_url(url)
            name = f'{audio_title[:60]} {CREDIT}'.strip()
            name1 = f'{audio_title} {CREDIT}'.strip()

            if "youtube.com" in url or "youtu.be" in url:
                prog = await m.reply_text(f"<i><b>Audio Downloading</b></i>\n<blockquote><b>{str(count).zfill(3)}) {name1}</b></blockquote>")
                cmd = f'yt-dlp -x --audio-format mp3 {ck_arg} --concurrent-fragments 16 "{url}" -o "{name}.%(ext)s" {aria_arg}'
                print(f"Running command: {cmd}")
                proc = await asyncio.create_subprocess_shell(cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                await proc.communicate()
                if not os.path.exists(f'{name}.mp3') and aria_arg:
                    # Retry without aria2c
                    cmd_fb = f'yt-dlp -x --audio-format mp3 {ck_arg} --concurrent-fragments 16 "{url}" -o "{name}.%(ext)s"'
                    proc = await asyncio.create_subprocess_shell(cmd_fb, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                    await proc.communicate()
                if os.path.exists(f'{name}.mp3'):
                    await prog.delete(True)
                    print(f"File {name}.mp3 exists, attempting to send...")
                    try:
                        await bot.send_document(chat_id=m.chat.id, document=f'{name}.mp3', caption=f'**🎵 Title : **[{str(count).zfill(3)}] - {name1}.mp3\n\n🔗**Video link** : {url}\n\n🌟** Extracted By **: {CREDIT}')
                        os.remove(f'{name}.mp3')
                        count+=1
                    except Exception as e:
                        await m.reply_text(f'⚠️**Downloading Failed**⚠️\n**Name** =>> `{str(count).zfill(3)} {name1}`\n**Url** =>> {url}', disable_web_page_preview=True)
                        count+=1
                else:
                    await prog.delete(True)
                    await m.reply_text(f'⚠️**Downloading Failed**⚠️\n**Name** =>> `{str(count).zfill(3)} {name1}`\n**Url** =>> {url}', disable_web_page_preview=True)
                    count+=1
                               
    except Exception as e:
        await m.reply_text(f"<b>Failed Reason:</b>\n<blockquote><b>{str(e)}</b></blockquote>")
    finally:
        globals.finish_task(user_id)
        await m.reply_text("<blockquote><b>YouTube Music task finished</b></blockquote>")

#========================================================================================================================================================================================================
async def y2t_handler(bot: Client, message: Message):
    user_id = str(message.from_user.id)
    
    editable = await message.reply_text(
        f"<blockquote><b>Send YouTube Website/Playlist link for convert in .txt file</b></blockquote>"
    )

    try:
        input_message: Message = await bot.listen(message.chat.id, timeout=120)
    except asyncio.TimeoutError:
        await editable.edit_text("⌛ No link received. Send /y2t again when ready.")
        return
    youtube_link = (input_message.text or "").strip()
    await input_message.delete(True)
    await editable.delete(True)
    if "://" not in youtube_link:
        await message.reply_text("❌ Send a YouTube link (https://...).")
        return

    # Fetch the YouTube information using yt-dlp with cookies
    ydl_opts = {
        'quiet': True,
        'extract_flat': True,
        'skip_download': True,
        'force_generic_extractor': True,
        'forcejson': True,
        'cookiefile': cookies_file_path if cookies_file_path and os.path.isfile(cookies_file_path) else None,
    }

    def _extract():
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            return ydl.extract_info(youtube_link, download=False)

    if youtube_link:
        try:
            # Run in a thread: a long playlist used to freeze the whole bot.
            result = await asyncio.to_thread(_extract)
            if 'entries' in result:
                title = result.get('title', 'youtube_playlist')
            else:
                title = result.get('title', 'youtube_video')
        except yt_dlp.utils.DownloadError as e:
            await message.reply_text(
                f"<blockquote>{str(e)}</blockquote>"
            )
            return

    # Extract the YouTube links
    videos = []
    if 'entries' in result:
        for entry in result['entries']:
            video_title = entry.get('title', 'No title')
            url = entry.get('url') or entry.get('webpage_url')
            if url:
                videos.append(f"{video_title}: {url}")
    else:
        video_title = result.get('title', 'No title')
        url = result.get('webpage_url') or result.get('url') or youtube_link
        videos.append(f"{video_title}: {url}")

    # Create and save the .txt file with the custom name
    safe_title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', str(title)).strip(' .')[:80] or 'youtube'
    txt_file = os.path.join("downloads", f'{safe_title}.txt')
    os.makedirs(os.path.dirname(txt_file), exist_ok=True)  # Ensure the directory exists
    with open(txt_file, 'w', encoding='utf-8') as f:
        f.write('\n'.join(videos))

    # Send the generated text file to the user with a pretty caption
    await message.reply_document(
        document=txt_file,
        caption=f'<a href="{youtube_link}">__**Click Here to Open Link**__</a>\n<blockquote>{title}.txt</blockquote>\n'
    )

    # Remove the temporary text file after sending
    os.remove(txt_file)
    
