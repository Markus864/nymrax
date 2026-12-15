"""Vision endpoint for companion apps (phone camera, camera glasses).

Wire it into the server with one line in ``create_app``::

    from . import vision_api
    vision_api.register(app)

Route
-----
POST /vision/ask   multipart/form-data
    image     the JPEG (or PNG/WebP) frame, required
    question  what to ask about it, optional (default: describe what you see)
    -> {"answer": "..."}

The request needs the same ``Authorization: Bearer <NYMRAX_API_TOKEN>`` header
as every other route (the server's before_request guard applies). The image is
held in memory only: it is sent to the configured model and then dropped. It
is never written to disk by this module.
"""
from __future__ import annotations

import logging
from typing import Any

from flask import Flask, jsonify, request

from .. import config

log = logging.getLogger("nymrax.vision")

MAX_IMAGE_BYTES = 8 * 1024 * 1024
DEFAULT_QUESTION = "Describe what you see in this picture in one or two short sentences."
DEMO_ANSWER = ("Demo mode: I can't look at the picture, but in a real run I would describe it here. "
               "It looks like a frame was received.")

# Magic numbers for the formats the model providers accept.
_SIGNATURES = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF")


def _looks_like_image(data: bytes) -> bool:
    if data.startswith(b"RIFF"):
        return data[8:12] == b"WEBP"
    return data.startswith(_SIGNATURES[:2])


def register(app: Flask) -> None:
    """Add ``POST /vision/ask`` to the app."""

    @app.post("/vision/ask")
    def vision_ask() -> Any:
        if request.content_length and request.content_length > MAX_IMAGE_BYTES + 64 * 1024:
            return jsonify({"error": "image too large (limit 8 MB)"}), 413
        upload = request.files.get("image")
        if upload is None:
            return jsonify({"error": "an 'image' file field is required"}), 400
        data = upload.read(MAX_IMAGE_BYTES + 1)
        if not data:
            return jsonify({"error": "the image is empty"}), 400
        if len(data) > MAX_IMAGE_BYTES:
            return jsonify({"error": "image too large (limit 8 MB)"}), 413
        question = str(request.form.get("question", "")).strip()[:2000] or DEFAULT_QUESTION

        if config.load().demo:
            return jsonify({"answer": DEMO_ANSWER, "demo": True})
        if not _looks_like_image(data):
            return jsonify({"error": "the file is not a JPEG, PNG or WebP image"}), 400

        from ..models import ModelError, chat  # late import: keeps the module light

        try:
            answer = chat(question, images=[data], purpose="main",
                          system="You describe camera frames for a person who is looking at the same "
                                 "scene. Be brief and concrete. Say so if you cannot tell.")
        except ModelError as exc:
            log.warning("vision request failed: %s", exc)
            return jsonify({"error": str(exc)}), 502
        return jsonify({"answer": answer})
