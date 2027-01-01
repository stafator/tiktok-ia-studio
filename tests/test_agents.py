import base64
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mistralai import agents

import main


class FakeSandbox:
    def __init__(self, files=None):
        self.files = files or {}
        self.commands = []

    async def execute(self, command, *, cwd=None, timeout_seconds=None, env=None):
        self.commands.append(
            {
                "command": command,
                "cwd": cwd,
                "timeout_seconds": timeout_seconds,
                "env": env,
            }
        )
        return SimpleNamespace(exit_code=0, stdout="", stderr="")

    async def read_file(self, path, max_bytes=1024 * 1024):
        return self.files[path]


class FakeFiles:
    def __init__(self):
        self.uploads = []

    def upload(self, *, file):
        self.uploads.append(file)
        return SimpleNamespace(id="file-123", filename=file.file_name)


class FakeSpeech:
    def __init__(self):
        self.requests = []

    def complete(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(
            audio_data=base64.b64encode(b"generated audio").decode("ascii")
        )


class FakeClient:
    def __init__(self):
        self.files = FakeFiles()
        self.audio = SimpleNamespace(speech=FakeSpeech())


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def test_agent_tree(self):
        self.assertEqual(main.agent.name, "video-director")
        self.assertIn("imageio-ffmpeg", main.SANDBOX_SETUP_SCRIPT)
        self.assertEqual(
            [subagent.name for subagent in main.agent.subagents],
            ["image-creator", "scene-animator", "voice-creator"],
        )
        self.assertEqual(len(main.image_creator.tools), 1)
        self.assertFalse(main.scene_animator.tools)
        self.assertEqual(len(main.voice_creator.tools), 3)

    def test_sandbox_selection(self):
        with patch.dict(os.environ, {"TIKTOK_LOCAL_DOCKER": "0"}):
            self.assertIsInstance(main._build_sandbox(), agents.MistralSandbox)
        with patch.dict(os.environ, {"TIKTOK_LOCAL_DOCKER": "1"}):
            self.assertIsInstance(main._build_sandbox(), agents.LocalDockerSandbox)

    async def test_speech_requires_exactly_one_voice_source(self):
        ctx = SimpleNamespace(sandbox=FakeSandbox())
        with self.assertRaises(agents.ToolError):
            await main.generate_speech.__wrapped__(
                ctx,
                text="Bonjour",
                output_path="voice.mp3",
            )
        with self.assertRaises(agents.ToolError):
            await main.generate_speech.__wrapped__(
                ctx,
                text="Bonjour",
                output_path="voice.mp3",
                voice_id="voice-1",
                reference_audio_path="reference.mp3",
            )

    async def test_speech_generates_uploads_and_downloads(self):
        sandbox = FakeSandbox()
        ctx = SimpleNamespace(sandbox=sandbox)
        client = FakeClient()
        with (
            patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}),
            patch("main.Mistral", return_value=client),
        ):
            result = await main.generate_speech.__wrapped__(
                ctx,
                text="Bonjour",
                output_path="voice.mp3",
                voice_id="voice-1",
                language="fr",
            )

        self.assertEqual(result, {"file_id": "file-123", "path": "voice.mp3"})
        request = client.audio.speech.requests[0]
        self.assertEqual(request["input"], "Bonjour")
        self.assertEqual(request["voice_id"], "voice-1")
        self.assertEqual(request["language"], "fr")
        self.assertTrue(request["watermarking"])
        self.assertEqual(client.files.uploads[0].content, b"generated audio")
        self.assertEqual(len(sandbox.commands), 1)
        self.assertNotIn("test-key", sandbox.commands[0]["command"])
        self.assertEqual(
            sandbox.commands[0]["env"]["MISTRAL_API_KEY"],
            "test-key",
        )

    async def test_upload_reads_sandbox_file(self):
        sandbox = FakeSandbox({"video.mp4": b"video bytes"})
        ctx = SimpleNamespace(sandbox=sandbox)
        client = FakeClient()
        with (
            patch.dict(os.environ, {"MISTRAL_API_KEY": "test-key"}),
            patch("main.Mistral", return_value=client),
        ):
            result = await main.upload_file.__wrapped__(ctx, file_path="video.mp4")

        self.assertEqual(result, {"file_id": "file-123", "file_name": "video.mp4"})
        self.assertEqual(client.files.uploads[0].content, b"video bytes")


if __name__ == "__main__":
    unittest.main()
