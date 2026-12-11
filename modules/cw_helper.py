"""
cw_helper.py — CareerWill download info extractor & N_m3u8DL-RE / yt-dlp downloader
Parses CareerWill URLs that embed decryption keys via #keysV1= fragment.
"""
import asyncio
import os
import shutil

from utils import safe_keys, shell_safe_url


def get_download_info(url: str):
    """
    Parse a CareerWill URL containing '#keysV1=' embedded key info.

    Returns:
        (clean_url: str, keys_string: str | None)
        keys_string is formatted as '--key KID:KEY --key ...' ready for mp4decrypt,
        or None if no keys are present.
    """
    if "#keysV1=" not in url:
        return url, None

    try:
        base_url, keys_part = url.split("#keysV1=", 1)
        raw_keys = [k.strip() for k in keys_part.split(",") if k.strip()]
        if not raw_keys:
            return base_url.strip(), None
        keys_string = safe_keys(" ".join(f"--key {k}" for k in raw_keys)) or None
        return base_url.strip(), keys_string
    except Exception as e:
        print(f"cw_helper.get_download_info error: {e}")
        return url, None


async def download_video_with_nre(mpd_url: str, keys_string: str, output_name: str, quality: str = "720"):
    """
    Download an MPD/M3U8 stream using N_m3u8DL-RE if installed,
    falling back seamlessly to saini.decrypt_and_merge_video (for DRM keys)
    or async yt-dlp (for unencrypted HLS/MPD).
    """
    keys_string = safe_keys(keys_string)
    mpd_url = shell_safe_url(mpd_url)
    out_file = f"{output_name}.mp4"
    nre_bin = shutil.which("N_m3u8DL-RE") or shutil.which("n_m3u8dl-re")

    if nre_bin:
        key_args = ""
        if keys_string:
            for part in keys_string.split():
                if ":" in part and not part.startswith("--"):
                    key_args += f' --key "{part}"'
        cmd = (
            f'"{nre_bin}" "{mpd_url}" {key_args} '
            f'--save-name "{output_name}" -M format=mp4 '
            f'--thread-count 16 --download-retry-count 5 --auto-select'
        )
        proc = await asyncio.create_subprocess_shell(
            cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        for cand in (out_file, f"{output_name}.mkv"):
            if os.path.isfile(cand) and os.path.getsize(cand) > 0:
                return cand

    # Fallback 1: MPD with DRM keys -> saini.decrypt_and_merge_video
    if keys_string and keys_string.strip():
        try:
            import saini as helper
            work_dir = f"downloads/cw_{abs(hash(output_name)) % 100000}"
            res = await helper.decrypt_and_merge_video(mpd_url, keys_string, work_dir, os.path.basename(output_name), quality)
            if res and os.path.isfile(res) and os.path.getsize(res) > 0:
                return res
        except Exception as e:
            print(f"cw_helper fallback decrypt_and_merge_video failed: {e}")

    # Fallback 2: Direct async yt-dlp (handles HLS / unencrypted MPD / direct streams)
    cmd = (
        f'yt-dlp --concurrent-fragments 16 -R 10 --fragment-retries 15 '
        f'--no-check-certificate -f "bv*[height<={quality}]+ba/b[height<={quality}]/b" '
        f'--merge-output-format mp4 -o "{output_name}.%(ext)s" "{mpd_url}"'
    )
    proc = await asyncio.create_subprocess_shell(
        cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    await proc.communicate()
    for cand in (out_file, f"{output_name}.mkv", f"{output_name}.webm", output_name):
        if os.path.isfile(cand) and os.path.getsize(cand) > 0:
            return cand
    return None
