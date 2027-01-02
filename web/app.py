import asyncio
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import gradio as gr
import requests
from mutagen.mp3 import MP3

import imageio_ffmpeg
import edge_tts

IMAGE_URL = "https://image.pollinations.ai/prompt/{prompt}?width=768&height=1344&nologo=true"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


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
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=240,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-2000:])


def build_video(
    image_path: Path,
    voice_path: Path,
    output_path: Path,
    music_path: str | None,
) -> None:
    duration = min(30.0, max(3.0, MP3(str(voice_path)).info.length + 0.5))
    frames = int(duration * 25)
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
        f"zoompan=z='min(zoom+0.0005,1.1)':d={frames}:s=1080x1920:fps=25[v]"
    )
    if music_path:
        filter_complex = (
            video_filter
            + ";[1:a]apad[voice];[2:a]volume=0.15[music];"
            + "[voice][music]amix=inputs=2:duration=first:dropout_transition=0[a]"
        )
        audio_map = "[a]"
    else:
        filter_complex = video_filter + ";[1:a]apad[a]"
        audio_map = "[a]"

    command.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            audio_map,
            "-t",
            str(duration),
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
):
    prompt = prompt.strip()
    voice_text = voice_text.strip() or prompt
    if not prompt:
        raise gr.Error("Décris d’abord ta vidéo.")
    if len(prompt) > 500 or len(voice_text) > 500:
        raise gr.Error("Garde la description et le texte à moins de 500 caractères.")

    directory = Path(tempfile.mkdtemp(prefix="tiktok-web-"))
    try:
        image_path = await asyncio.to_thread(download_image, prompt, directory)
        voice_path = await generate_voice(voice_text, voice, directory)
        output_path = directory / "video.mp4"
        await asyncio.to_thread(
            build_video,
            image_path,
            voice_path,
            output_path,
            music_path,
        )
    except Exception as error:
        raise gr.Error(f"La génération a échoué : {error}") from error

    return str(image_path), str(voice_path), str(output_path)


with gr.Blocks(title="Studio vidéo IA") as demo:
    gr.Markdown("# Studio vidéo IA\nDécris ta vidéo et obtiens une image, une voix et un MP4 vertical.")
    prompt = gr.Textbox(
        label="Ta idée",
        placeholder="Ex : un chat qui danse sur un toit la nuit",
        lines=3,
    )
    voice_text = gr.Textbox(
        label="Texte à dire",
        placeholder="Si vide, la description servira aussi de texte à la voix",
        lines=3,
    )
    voice = gr.Dropdown(
        label="Voix",
        choices=["fr-FR-DeniseNeural", "fr-FR-HenriNeural"],
        value="fr-FR-DeniseNeural",
    )
    music = gr.Audio(label="Musique (optionnel)", type="filepath")
    button = gr.Button("Créer la vidéo", variant="primary")
    image_output = gr.Image(label="Image générée", type="filepath")
    audio_output = gr.Audio(label="Voix générée", type="filepath")
    video_output = gr.Video(label="Vidéo finale")
    button.click(
        generate_video,
        inputs=[prompt, voice_text, voice, music],
        outputs=[image_output, audio_output, video_output],
    )


if __name__ == "__main__":
    demo.launch(server_name="127.0.0.1", server_port=7860, share=False)
