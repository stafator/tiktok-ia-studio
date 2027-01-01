# tiktok-ia-studio

Agents SDK project for creating original vertical TikTok entertainment videos.

## Agents

- `video-director`: coordinates the production, reviews the assets, edits the final 9:16 video with FFmpeg and uploads the MP4 to Mistral Files.
- `image-creator`: generates original images with Mistral image generation and downloads them into the shared sandbox.
- `scene-animator`: animates images and scenes with FFmpeg in the shared sandbox.
- `voice-creator`: generates marked MP3 voices with Mistral TTS, using preset voices or an authorized reference recording.

The root agent shares one sandbox with its subagents. By default it uses `MistralSandbox`; with `TIKTOK_LOCAL_DOCKER=1`, it uses `LocalDockerSandbox` for local development. The sandbox setup installs a static FFmpeg binary through `imageio-ffmpeg`.

## Run locally

Set `MISTRAL_API_KEY` in `.env`, with a key from Studio's [API keys](https://console.mistral.ai/api-keys) page. `.env` is git-ignored: never commit it.

For local Docker testing, also add `TIKTOK_LOCAL_DOCKER=1` to `.env`:

```bash
MISTRAL_API_KEY=your_key
TIKTOK_LOCAL_DOCKER=1
```

Then run:

```bash
uv sync --frozen
uv run --env-file .env agents info
uv run --env-file .env agents chat
```

## Tests

```bash
AGENTS_SDK_EXPERIMENTAL_WARNINGS=0 uv run --frozen python -m unittest discover -s tests -v
```

## Deployment

Without `TIKTOK_LOCAL_DOCKER`, the root agent uses `MistralSandbox` and `file_uploads=True`. Deployment requires a hardened managed agent and the `cloud_user` workspace role. The Mistral identity must also have access to TTS and Files APIs. No API key, reference recording or produced media is committed to the repository.

The agents do not publish content automatically. Voice cloning and music use require confirmed rights and consent.
