"""Fetch one authorized media file and prepare an MP4 or audio-only MP3 in a private job folder."""
import ipaddress
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.parse import unquote, urljoin, urlsplit

from whisper_local.core.engine import NO_WINDOW, emit, get_youtube_media, youtube_url
from whisper_local.system.platform_support import tool_path


VIDEO_QUALITY = {"最高画質": 0, "2160p（4K）": 2160, "1440p": 1440, "1080p（フルHD）": 1080,
                 "720p（HD）": 720, "480p": 480, "360p": 360}
AUDIO_QUALITY = {"320 kbps": 320, "192 kbps": 192, "128 kbps": 128, "96 kbps": 96}
QUALITIES = {"mp4": VIDEO_QUALITY, "mp3": AUDIO_QUALITY}
# Do not hand a remote URL, a playlist or a format that opens additional files to FFmpeg.
FORMATS = "mov,matroska,webm,avi,asf,mpeg,mpegts,mp3,ogg,wav,flac,aac"


def download_source(value):
    """Return a canonical YouTube link or a single direct HTTP(S) file URL."""
    value = value.strip()
    if not value or re.search(r"[\x00-\x20\\\x7f]", value):
        raise ValueError("動画のURLを1つ入力してください。")
    if "://" not in value:
        return "youtube", youtube_url(value)
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        raise ValueError("URLの形式を確認してください。") from None
    if (parts.scheme not in ("https", "http") or not host or port == 0
            or parts.username is not None or "%" in parts.netloc):
        raise ValueError("ログイン情報を含まない https または http のURLを指定してください。")
    services = ("youtube.com", "youtu.be", "youtube-nocookie.com", "googlevideo.com")
    if any(host == domain or host.endswith("." + domain) for domain in services):
        return "youtube", youtube_url(value)
    if parts.path.lower().endswith((".m3u", ".m3u8", ".mpd", ".html", ".htm")):
        raise ValueError("再生ページや配信リストには対応していません。動画ファイルの直接リンクを指定してください。")
    return "direct", parts._replace(fragment="").geturl()


def checked_redirect(url, location):
    kind, target = download_source(urljoin(url, location))
    old, new = urlsplit(url), urlsplit(target)
    if kind != "direct" or (old.scheme == "https" and new.scheme != "https"):
        raise ValueError("転送先に接続できません。配布元の直接リンクを確認してください。")
    if old.netloc != new.netloc:
        # Only visit a private server if the user explicitly entered that server.
        addresses = socket.getaddrinfo(new.hostname, new.port, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise ValueError("この転送先には接続できません。配布元の直接リンクを確認してください。")
    return target


def fetch_file(url, job):
    import requests

    path = job / "source.media"
    name = Path(unquote(urlsplit(url).path)).stem
    emit("status", text="配布元に接続しています…")
    try:
        with requests.Session() as session:
            session.trust_env = False  # Never send saved .netrc credentials to a pasted URL.
            for _ in range(6):
                session.cookies.clear()
                with session.get(url, stream=True, timeout=(10, 25), allow_redirects=False,
                                 headers={"Accept-Encoding": "identity"}) as response:
                    if response.is_redirect:
                        url = checked_redirect(url, response.headers["Location"])
                        continue
                    if response.status_code != 200:
                        raise ValueError(f"取得できませんでした（HTTP {response.status_code}）。"
                                         "URLの有効期限や公開状態を確認してください。")
                    mime = response.headers.get("Content-Type", "").lower()
                    if mime.startswith("text/") or any(t in mime for t in ("html", "json", "mpegurl", "xml")):
                        raise ValueError("動画ファイルが見つかりません。配布元のダウンロード用リンクを指定してください。")
                    length = response.headers.get("Content-Length", "")
                    total = int(length) if length.isdecimal() and not response.headers.get("Content-Encoding") else 0
                    count = 0
                    last = 0.
                    with path.open("xb") as output:
                        for block in response.iter_content(256 * 1024):
                            count += output.write(block)
                            now = time.monotonic()
                            if now - last >= .3:
                                last = now
                                size = f"{count / 1048576:.1f} MB"
                                if total:
                                    size += f" / {total / 1048576:.1f} MB"
                                emit("status", text="ダウンロード中… " + size,
                                     percent=100 * count / total if total else None)
                    if not count or (total and count != total):
                        raise ValueError("ファイルを最後まで取得できませんでした。再度お試しください。")
                    return path, name or "ダウンロード"
        raise ValueError("転送が繰り返されています。配布元のURLを確認してください。")
    except (requests.RequestException, socket.gaierror):
        raise ValueError("ダウンロードできませんでした。ネット接続とURLを確認してください。") from None


def video_filter(limit):
    # Use the short side for landscape and portrait, including auto-rotated inputs.
    factor = f"min(1,{limit}/min(iw*sar,ih))" if limit else "1"
    return f"scale=w='round(iw*sar*{factor}/2)*2':h='round(ih*{factor}/2)*2',setsar=1"


def inspect_streams(command):
    # The portable Windows installation ships ffmpeg without ffprobe.
    result = subprocess.run([*command, "-map", "0:V:0?", "-map", "0:a:0?", "-t", "0", "-c", "copy",
                             "-f", "null", "-"], capture_output=True, timeout=60, creationflags=NO_WINDOW)
    detail = result.stderr.decode("utf8", "replace")
    if result.returncode:
        raise ValueError("動画を読み込めませんでした。MP4やWebMなどの動画ファイルを指定してください。")
    streams = detail.rpartition("Output #0")[2]
    video = re.search(r"Stream #0:\d+.*?Video: (.*)", streams)
    audio = re.search(r"Stream #0:\d+.*?Audio: (.*)", streams)
    timecode = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", detail)
    duration = 0
    if timecode:
        h, m, s = map(float, timecode.groups())
        duration = h * 3600 + m * 60 + s
    return video[1] if video else "", audio[1] if audio else "", duration


def encoding_options(fmt, quality, video, audio):
    if fmt == "mp3":
        if not audio:
            raise ValueError("この動画には保存できる音声がありません。")
        return ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", f"{quality}k", "-ar", "44100", "-ac", "2"]
    if not video:
        raise ValueError("映像が見つかりません。「音声のみ」を選ぶか、別のURLを指定してください。")
    options = ["-map", "0:V:0", "-map", "0:a:0?"]
    size = re.search(r", (\d+)x(\d+)\b", video)
    # Keep the original encoded streams when already compatible and within the selected limit.
    if (video.startswith("h264 ") and re.search(r"\byuv420p\b", video) and size
            and (not quality or min(map(int, size.groups())) <= quality)):
        options += ["-c:v", "copy"]
    else:
        options += ["-vf", video_filter(quality), "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                    "-pix_fmt", "yuv420p"]
    if audio:
        options += ["-c:a", "copy"] if audio.startswith("aac ") else ["-c:a", "aac", "-b:a", "192k"]
    return [*options, "-movflags", "+faststart"]


def convert(source, output, fmt, quality):
    command = [str(tool_path("ffmpeg")), "-nostdin", "-hide_banner", "-n", "-xerror",
               "-protocol_whitelist", "file", "-format_whitelist", FORMATS, "-i", str(source)]
    video, audio, duration = inspect_streams(command)
    options = encoding_options(fmt, quality, video, audio)
    label = f"{fmt.upper()}を作成しています…"
    emit("status", text=label)
    command += [*options, "-map_metadata", "-1", "-map_chapters", "-1", "-abort_on",
                "empty_output+empty_output_stream", "-progress", "pipe:1", "-nostats", str(output)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=NO_WINDOW) as proc:
        for line in proc.stdout:
            key, _, value = line.strip().partition(b"=")
            if key == b"out_time_us" and duration and value.isdigit():
                pct = min(99, int(value) / (duration * 10000))
                emit("status", text=f"{label} {pct:.0f}%", percent=pct)
        if proc.wait() or not output.is_file() or not output.stat().st_size:
            raise ValueError("変換できませんでした。元のファイルが再生できるか、保存先に空き容量があるか確認してください。")


def saved_quality(output, fmt, quality):
    video, audio, _ = inspect_streams([str(tool_path("ffmpeg")), "-nostdin", "-hide_banner",
                                       "-protocol_whitelist", "file", "-i", str(output)])
    if fmt == "mp3":
        if video or not audio:
            raise ValueError("音声を保存できませんでした。")
        return f"MP3　{quality} kbps"
    size = re.search(r", (\d+)x(\d+)\b", video)
    if not size or (quality and min(map(int, size.groups())) > quality):
        raise ValueError("指定した画質で映像を保存できませんでした。")
    return f"MP4　{size[1]} × {size[2]}　" + ("音声あり" if audio else "音声なし")


def prepare_download(request, folder):
    if request.get("authorized") is not True:
        raise ValueError("配布元と必要な権利者の許可を確認してください。")
    fmt, quality = request["format"], request["quality"]
    if fmt not in QUALITIES or type(quality) is not int or quality not in QUALITIES[fmt].values():
        raise ValueError("保存形式と品質を選び直してください。")
    kind, url = download_source(request["url"])
    if not tool_path("ffmpeg").is_file():
        raise ValueError("動画変換用のFFmpegがありません。アプリのセットアップを確認してください。")
    if kind == "youtube":
        source, title = get_youtube_media(url, folder, video=fmt == "mp4", save_quality=quality)
    else:
        source, title = fetch_file(url, folder)
    if source.resolve().parent != folder.resolve() or not source.is_file():
        raise ValueError("動画を取得できませんでした。")
    emit("status", text="映像と音声を確認しています…")
    output = folder / ("ready." + fmt)
    convert(source, output, fmt, quality)
    return title, saved_quality(output, fmt, quality)


if __name__ == "__main__":
    from whisper_local.system.native_errors import handle_native_errors
    handle_native_errors()
    try:
        request = json.load(sys.stdin)
        title, detail = prepare_download(request, Path(request["folder"]))
        emit("ready", title=title, detail=detail)
    except (ValueError, RuntimeError) as exc:
        emit("error", text=str(exc))
        sys.exit(1)
    except Exception:
        emit("error", text="保存できませんでした。ネット接続、保存先の空き容量と書き込み権限を確認してください。")
        sys.exit(1)
