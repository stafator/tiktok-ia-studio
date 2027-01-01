import asyncio
import base64
import mimetypes
import os
import shlex
from pathlib import Path

from mistralai import agents
from mistralai.agents import experimental
from mistralai.client import Mistral
from mistralai.client.models.file import File

MODEL = "mistral-large-latest"
TTS_MODEL = "voxtral-mini-tts-3-0"
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_REFERENCE_AUDIO_BYTES = 30 * 1024 * 1024

SANDBOX_SETUP_SCRIPT = """
set -e
uv pip install --system imageio-ffmpeg
mkdir -p /workspace/.bin
ln -sf "$(python3 -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" /workspace/.bin/ffmpeg
/workspace/.bin/ffmpeg -version
"""

LOCAL_DOCKER_SETUP_SCRIPT = """
set -e
python3 -m pip install --quiet imageio-ffmpeg
mkdir -p /workspace/.bin
ln -sf "$(python3 -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" /workspace/.bin/ffmpeg
/workspace/.bin/ffmpeg -version
"""


def _local_docker_enabled() -> bool:
    return os.environ.get("TIKTOK_LOCAL_DOCKER") == "1"


def _build_sandbox():
    if _local_docker_enabled():
        return agents.LocalDockerSandbox(
            setup_script=LOCAL_DOCKER_SETUP_SCRIPT,
            setup_script_timeout_seconds=600,
            default_exec_timeout_seconds=600,
            network=agents.Network.all(),
        )
    return agents.MistralSandbox(
        setup_script=SANDBOX_SETUP_SCRIPT,
        setup_script_timeout_seconds=600,
        default_exec_timeout_seconds=600,
        network=agents.Network.all(),
    )


LOCAL_DOCKER = _local_docker_enabled()
SANDBOX = _build_sandbox()
FILE_UPLOAD_INSTRUCTIONS = (
    "Pour le test local, place les fichiers dans /workspace du sandbox Docker."
    if LOCAL_DOCKER
    else "Les fichiers téléversés dans la session sont copiés dans le sandbox avec materialize_resource."
)


def _api_key() -> str:
    key = os.environ.get("MISTRAL_API_KEY")
    if not key:
        raise agents.ToolError("MISTRAL_API_KEY is not configured.")
    return key


def _api_url() -> str:
    return os.environ.get("MISTRAL_API_URL", "https://api.mistral.ai").rstrip("/")


async def _run_sandbox(
    ctx: agents.ToolCallbackContext,
    command: str,
    *,
    env: dict[str, str] | None = None,
    timeout_seconds: int = 600,
):
    result = await ctx.sandbox.execute(
        command,
        timeout_seconds=timeout_seconds,
        env=env,
    )
    if result.exit_code != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise agents.ToolError(f"Sandbox command failed: {detail}")
    return result


async def _upload_bytes(
    client: Mistral,
    file_name: str,
    content: bytes,
    content_type: str | None,
):
    return await asyncio.to_thread(
        client.files.upload,
        file=File(
            fileName=file_name,
            content=content,
            content_type=content_type,
        ),
    )


async def _download_to_sandbox(
    ctx: agents.ToolCallbackContext,
    file_id: str,
    output_path: str,
    api_key: str,
) -> None:
    url = f"{_api_url()}/v1/files/{file_id}/content"
    command = (
        'curl -fsSL -H "Authorization: Bearer $MISTRAL_API_KEY" '
        f"{shlex.quote(url)} -o {shlex.quote(output_path)}"
    )
    await _run_sandbox(ctx, command, env={"MISTRAL_API_KEY": api_key})


@agents.tool(
    name="mistral_download_file",
    description="Download a Mistral Files file into the shared sandbox.",
)
async def download_file(
    ctx: agents.ToolCallbackContext,
    /,
    file_id: str,
    output_path: str,
) -> dict[str, str]:
    await _download_to_sandbox(ctx, file_id, output_path, _api_key())
    return {"file_id": file_id, "path": output_path}


@agents.tool(
    name="mistral_upload_file",
    description="Upload a sandbox file to Mistral Files and return its file ID.",
)
async def upload_file(
    ctx: agents.ToolCallbackContext,
    /,
    file_path: str,
) -> dict[str, str]:
    content = await ctx.sandbox.read_file(file_path, max_bytes=MAX_FILE_BYTES)
    response = await _upload_bytes(
        Mistral(api_key=_api_key()),
        Path(file_path).name,
        content,
        mimetypes.guess_type(file_path)[0],
    )
    return {"file_id": response.id, "file_name": response.filename}


@agents.tool(
    name="mistral_generate_speech",
    description="Generate a marked MP3 voice with Mistral TTS and save it in the shared sandbox.",
)
async def generate_speech(
    ctx: agents.ToolCallbackContext,
    /,
    text: str,
    output_path: str,
    voice_id: str | None = None,
    reference_audio_path: str | None = None,
    language: str | None = None,
) -> dict[str, str]:
    if not text.strip():
        raise agents.ToolError("Speech text cannot be empty.")
    if bool(voice_id) == bool(reference_audio_path):
        raise agents.ToolError("Provide exactly one of voice_id or reference_audio_path.")

    api_key = _api_key()
    client = Mistral(api_key=api_key)
    request = {
        "input": text,
        "model": TTS_MODEL,
        "response_format": "mp3",
        "watermarking": True,
    }
    if reference_audio_path:
        reference = await ctx.sandbox.read_file(
            reference_audio_path,
            max_bytes=MAX_REFERENCE_AUDIO_BYTES,
        )
        request["ref_audio"] = base64.b64encode(reference).decode("ascii")
    else:
        request["voice_id"] = voice_id
    if language:
        request["language"] = language

    response = await asyncio.to_thread(client.audio.speech.complete, **request)
    audio = base64.b64decode(response.audio_data)
    uploaded = await _upload_bytes(
        client,
        Path(output_path).name,
        audio,
        "audio/mpeg",
    )
    await _download_to_sandbox(ctx, uploaded.id, output_path, api_key)
    return {"file_id": uploaded.id, "path": output_path}


image_creator = agents.Subagent(
    name="image-creator",
    description="Creates original vertical images for TikTok entertainment videos.",
    instructions=(
        "Tu es spécialiste de la création d'images pour des vidéos TikTok de divertissement. "
        "Utilise generate_image avec des prompts originaux au format vertical 9:16. "
        "Télécharge immédiatement chaque image générée dans le sandbox avec curl avant l'expiration "
        "de son URL signée, puis rends son chemin. Ne ajoute pas de texte dans les images sauf demande."
    ),
    tools=[experimental.pattern.tool.generate_image],
    builtins=agents.Builtins(subagents=False),
)

scene_animator = agents.Subagent(
    name="scene-animator",
    description="Animates images and scenes with FFmpeg in the shared sandbox.",
    instructions=(
        "Tu es expert en animation FFmpeg pour TikTok. Utilise le shell du sandbox partagé "
        "et /workspace/.bin/ffmpeg pour créer des clips verticaux 1080x1920 avec zoom, panoramique, "
        "parallaxe simple et transitions fluides. Rends les chemins des clips produits."
    ),
    tools=[],
    builtins=agents.Builtins(subagents=False),
)

voice_creator = agents.Subagent(
    name="voice-creator",
    description="Creates preset or authorized cloned character voices with Mistral TTS.",
    instructions=(
        "Tu es spécialiste des voix de personnages IA. Utilise mistral_generate_speech avec une voix "
        "préréglée ou un échantillon audio dont les droits et le consentement sont confirmés. "
        "Ne clone jamais une voix sans cette confirmation. Rends le file_id et le chemin du MP3."
    ),
    tools=[generate_speech, download_file, upload_file],
    builtins=agents.Builtins(subagents=False),
)

agent = agents.Agent(
    model=MODEL,
    name="video-director",
    description="Directs and edits vertical TikTok entertainment videos with three specialist agents.",
    instructions=(
        "Tu es le directeur et le monteur expert de vidéos TikTok de divertissement. "
        "Coordonne image-creator, scene-animator et voice-creator, attends tous leurs résultats et "
        "vérifie les fichiers avant le montage. Assemble avec FFmpeg les scènes, la voix au bon moment, "
        "la musique, les transitions et les sous-titres au format vertical 9:16. "
        f"{FILE_UPLOAD_INSTRUCTIONS} "
        "Ne publie rien automatiquement. Demande une validation avant le montage final si un élément "
        "manque ou si les droits d'une voix ou d'une musique ne sont pas confirmés. "
        "Utilise mistral_upload_file pour enregistrer le MP4 final dans Mistral Files et rends son file_id."
    ),
    tools=[download_file, upload_file],
    environment=SANDBOX,
    file_uploads=not LOCAL_DOCKER,
    subagents=[image_creator, scene_animator, voice_creator],
)
