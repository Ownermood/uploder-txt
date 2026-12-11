import os
import re
import asyncio
import requests
import subprocess
from pyrogram import Client, filters
from pyrogram.types import Message

async def text_to_txt(bot: Client, message: Message):
    user_id = str(message.from_user.id)
    # Inform the user to send the text data and its desired file name
    editable = await message.reply_text(f"<blockquote><b>Welcome to the Text to .txt Converter!\nSend the **text** for convert into a `.txt` file.</b></blockquote>")
    try:
        input_message: Message = await bot.listen(message.chat.id, timeout=180)
    except asyncio.TimeoutError:
        await editable.edit_text("⌛ Nothing received. Send /t2t again when ready.")
        return
    if not input_message.text:
        await message.reply_text("**Send valid text data**")
        return

    text_data = input_message.text.strip()
    await input_message.delete()  # Corrected here
    
    await editable.edit("**🔄 Send file name or send /d for filename**")
    try:
        inputn: Message = await bot.listen(message.chat.id, timeout=120)
        raw_textn = (inputn.text or "/d").strip()
        await inputn.delete()
    except asyncio.TimeoutError:
        raw_textn = '/d'
    await editable.delete()

    # Only a plain file name: "../" or "/" could overwrite or delete bot files.
    custom_file_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', raw_textn).strip(' .')[:80]
    if raw_textn == '/d' or not custom_file_name:
        custom_file_name = 'txt_file'

    txt_file = os.path.join("downloads", f'{custom_file_name}.txt')
    os.makedirs(os.path.dirname(txt_file), exist_ok=True)  # Ensure the directory exists
    with open(txt_file, 'w', encoding='utf-8') as f:
        f.write(text_data)
        
    await message.reply_document(document=txt_file, caption=f"`{custom_file_name}.txt`\n\n<blockquote>You can now download your content! 📥</blockquote>")
    os.remove(txt_file)

# Define paths for uploaded file and processed file
UPLOAD_FOLDER = '/path/to/upload/folder'
EDITED_FILE_PATH = '/path/to/save/edited_output.txt'
