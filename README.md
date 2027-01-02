---
title: TikTok AI Studio
emoji: 🎬
colorFrom: purple
colorTo: pink
sdk: gradio
sdk_version: 6.34.0
app_file: app.py
pinned: false
---

# Studio vidéo IA

Une interface web simple pour créer une image, une voix et une vidéo MP4 verticale à partir d’une description.

## Utilisation locale

```bash
cd web
uv sync --frozen
uv run app.py
```

Ouvre ensuite `http://127.0.0.1:7860` dans ton navigateur.

## Hébergement

Le projet peut être utilisé comme **Space Gradio privé** sur Hugging Face. Le point d’entrée est `app.py` et les dépendances sont dans `requirements.txt`.

L’application n’active pas de lien public `share=True`. Pour un usage public, configure l’authentification et les règles de modération appropriées.

## Services utilisés

- Images : Pollinations.
- Voix : Edge TTS.
- Montage : FFmpeg via `imageio-ffmpeg`.
