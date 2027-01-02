import asyncio
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import edge_tts
import gradio as gr
import imageio_ffmpeg
import requests
from mutagen.mp3 import MP3

IMAGE_URL = "https://image.pollinations.ai/prompt/{prompt}?width=768&height=1344&nologo=true"
VIDEO_URL = "https://gen.pollinations.ai/video/{prompt}"
DEFAULT_VIDEO_MODEL = "bytedance/seedance-2.6-flash"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
THEME = gr.themes.Soft(primary_hue="purple", secondary_hue="pink")


def download_image(prompt: str, directory: Path) -> Path:
    url = IMAGE_URL.format(prompt=quote(prompt, safe=""))
    for attempt in range(3):
        response = requests.get(url, timeout=90)
        if response.status_code == 200:
            break
        if response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
            time.sleep(2**attempt)
            continue
        response.raise_for_status()
    if not response.headers.get("content-type", "").startswith("image/"):
        raise RuntimeError("Le service image a renvoyé une réponse invalide.")
    image_path = directory / "scene.jpg"
    image_path.write_bytes(response.content)
    return image_path


async def generate_voice(text: str, voice: str, directory: Path) -> Path:
    voice_path = directory / "voice.mp3"
    await edge_tts.Communicate(text, voice).save(str(voice_path))
    return voice_path


def run_ffmpeg(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True, timeout=240)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-2000:])


def probe_duration(path: Path) -> float:
    result = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True)
    match = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", result.stderr)
    if not match:
        raise RuntimeError("Impossible de lire la durée de la vidéo.")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def generate_ai_video(
    prompt: str,
    directory: Path,
    api_key: str,
    model: str,
    resolution: str,
) -> Path:
    url = VIDEO_URL.format(prompt=quote(prompt, safe=""))
    response = requests.get(
        url,
        params={
            "model": model,
            "duration": 5,
            "aspect_ratio": "9:16",
            "resolution": resolution,
        },
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=600,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"Pollinations vidéo ({response.status_code}) : {response.text[:400]}"
        )

    content_type = response.headers.get("content-type", "")
    if "json" in content_type:
        data = response.json()
        video_url = data.get("url") or data.get("video_url") or data.get("output")
        if isinstance(video_url, list):
            video_url = video_url[0] if video_url else None
        if not video_url and isinstance(data.get("data"), list) and data["data"]:
            first = data["data"][0]
            video_url = first.get("url") if isinstance(first, dict) else first
        if not isinstance(video_url, str):
            raise RuntimeError("La réponse vidéo de Pollinations est invalide.")
        response = requests.get(video_url, timeout=180)
        response.raise_for_status()

    video_path = directory / "ai-video.mp4"
    video_path.write_bytes(response.content)
    return video_path


def extract_thumbnail(video_path: Path, directory: Path) -> Path:
    thumbnail_path = directory / "thumbnail.jpg"
    result = subprocess.run(
        [FFMPEG, "-y", "-i", str(video_path), "-frames:v", "1", str(thumbnail_path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0 or not thumbnail_path.exists():
        raise RuntimeError(result.stderr[-1000:])
    return thumbnail_path


def combine_video_with_audio(
    ai_video_path: Path,
    voice_path: Path,
    output_path: Path,
    music_path: str | None,
) -> None:
    duration = min(
        30.0,
        max(probe_duration(ai_video_path), MP3(str(voice_path)).info.length),
    )
    duration_text = f"{duration:.2f}"
    command = [FFMPEG, "-y", "-i", str(ai_video_path), "-i", str(voice_path)]
    if music_path:
        command.extend(["-i", music_path])

    video_filter = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,setsar=1,tpad=stop_mode=clone:stop_duration={duration_text}[v]"
    )
    if music_path:
        filter_complex = (
            video_filter
            + ";[1:a]apad[voice];[2:a]volume=0.15[music];"
            + "[voice][music]amix=inputs=2:duration=first:dropout_transition=0[a]"
        )
    else:
        filter_complex = video_filter + ";[1:a]apad[a]"

    command.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-t",
            duration_text,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    run_ffmpeg(command)


def build_video(
    image_path: Path,
    voice_path: Path,
    output_path: Path,
    music_path: str | None,
) -> None:
    duration = min(30.0, max(3.0, MP3(str(voice_path)).info.length + 0.5))
    frames = int(duration * 25)
    duration_text = f"{duration:.2f}"
    command = [
        FFMPEG,
        "-y",
        "-loop",
        "1",
        "-i",
        str(image_path),
        "-i",
        str(voice_path),
    ]
    if music_path:
        command.extend(["-i", music_path])

    video_filter = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,"
        f"zoompan=z='min(zoom+0.0005,1.1)':d={frames}:s=1080x1920:fps=25,setsar=1[v]"
    )
    if music_path:
        filter_complex = (
            video_filter
            + ";[1:a]apad[voice];[2:a]volume=0.15[music];"
            + "[voice][music]amix=inputs=2:duration=first:dropout_transition=0[a]"
        )
    else:
        filter_complex = video_filter + ";[1:a]apad[a]"

    command.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-t",
            duration_text,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    run_ffmpeg(command)


async def generate_video(
    prompt: str,
    voice_text: str,
    voice: str,
    music_path: str | None,
    video_model: str = DEFAULT_VIDEO_MODEL,
    resolution: str = "720p",
):
    prompt = prompt.strip()
    voice_text = voice_text.strip() or prompt
    if not prompt:
        raise gr.Error("Décris d’abord ta vidéo.")

    directory = Path(tempfile.mkdtemp(prefix="tiktok-web-"))
    api_key = os.environ.get("POLLINATIONS_API_KEY")
    try:
        voice_task = generate_voice(voice_text, voice, directory)
        if api_key:
            ai_video_task = asyncio.to_thread(
                generate_ai_video,
                prompt,
                directory,
                api_key,
                video_model,
                resolution,
            )
            ai_video_path, voice_path = await asyncio.gather(ai_video_task, voice_task)
            thumbnail_path = await asyncio.to_thread(
                extract_thumbnail,
                ai_video_path,
                directory,
            )
            output_path = directory / "video.mp4"
            await asyncio.to_thread(
                combine_video_with_audio,
                ai_video_path,
                voice_path,
                output_path,
                music_path,
            )
            return str(thumbnail_path), str(voice_path), str(output_path)

        image_task = asyncio.to_thread(download_image, prompt, directory)
        image_path, voice_path = await asyncio.gather(image_task, voice_task)
        output_path = directory / "video.mp4"
        await asyncio.to_thread(
            build_video,
            image_path,
            voice_path,
            output_path,
            music_path,
        )
        return str(image_path), str(voice_path), str(output_path)
    except Exception as error:
        raise gr.Error(f"La génération a échoué : {error}") from error


with gr.Blocks(title="Studio vidéo IA") as demo:
    gr.Markdown("# 🎬 Studio vidéo IA\nDécris ta vidéo et obtiens une image, une voix et un MP4 vertical.")
    gr.Markdown(
        "**Vidéo IA réelle :** ajoute `POLLINATIONS_API_KEY` avec un solde dans `.env`. "
        "Sans clé, l’application utilise le mode image + FFmpeg."
    )
    prompt = gr.Textbox(
        label="Ta idée",
        placeholder="Ex : un chat qui danse sur un toit la nuit",
        lines=4,
    )
    voice_text = gr.Textbox(
        label="Texte à dire",
        placeholder="Si vide, la description servira aussi de texte à la voix",
        lines=4,
    )
    with gr.Row():
        voice = gr.Dropdown(
            label="Voix",
            choices=["fr-FR-DeniseNeural", "fr-FR-HenriNeural"],
            value="fr-FR-DeniseNeural",
        )
        video_model = gr.Dropdown(
            label="Modèle vidéo IA",
            choices=[
                "google/veo-3.1-fast",
                "bytedance/seedance-2.6-flash",
                "alibaba/happywan",
            ],
            value=DEFAULT_VIDEO_MODEL,
        )
        resolution = gr.Dropdown(
            label="Résolution",
            choices=["720p", "1080p"],
            value="720p",
        )
    music = gr.Audio(label="Musique (optionnel)", type="filepath")
    button = gr.Button("Créer la vidéo", variant="primary")
    image_output = gr.Image(label="Image ou aperçu", type="filepath")
    audio_output = gr.Audio(label="Voix générée", type="filepath")
    video_output = gr.Video(label="Vidéo finale")
    button.click(
        generate_video,
        inputs=[prompt, voice_text, voice, music, video_model, resolution],
        outputs=[image_output, audio_output, video_output],
    )


if __name__ == "__main__":
    demo.launch(server_name="127.0.0.1", server_port=7860, share=False, theme=THEME)
