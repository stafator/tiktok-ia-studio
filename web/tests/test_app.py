import unittest

import gradio as gr

from web.app import generate_video


class WebAppTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_prompt(self):
        with self.assertRaises(gr.Error):
            await generate_video("", "", "fr-FR-DeniseNeural", None)

if __name__ == "__main__":
    unittest.main()
