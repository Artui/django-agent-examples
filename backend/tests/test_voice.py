from __future__ import annotations

import json
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import AsyncClient
from rest_framework.authtoken.models import Token

from agent.transcribe import PHRASES, ScriptedTranscriptionBackend

AUTH = {"authorization": "Token demo-token-not-a-secret"}


@pytest.mark.django_db(transaction=True)
async def test_a_clip_comes_back_as_something_the_board_understands() -> None:
    """A stand-in that answered with filler would prove the endpoint and dead-end the demo."""
    await _seed()

    text = await _transcribe(b"x" * 12)

    assert text in PHRASES


@pytest.mark.django_db(transaction=True)
async def test_the_same_clip_always_transcribes_the_same_way() -> None:
    """The clip's size picks the phrase; a counter would make the tests depend on their order."""
    await _seed()
    clip = b"a" * 3

    assert await _transcribe(clip) == await _transcribe(clip)
    assert await _transcribe(clip) == PHRASES[3 % len(PHRASES)]


@pytest.mark.django_db(transaction=True)
async def test_an_empty_clip_still_answers() -> None:
    """A click quicker than the microphone hands over a zero-byte clip."""
    await _seed()

    assert await _transcribe(b"") == PHRASES[0]


@pytest.mark.django_db(transaction=True)
async def test_voice_is_refused_without_a_token() -> None:
    """The same closed default as every other route on this mount."""
    await _seed()

    response = await AsyncClient().post(
        "/agent/transcribe/",
        data={"audio": SimpleUploadedFile("clip.webm", b"x", content_type="audio/webm")},
    )

    assert response.status_code in (401, 403)


async def test_the_backend_is_a_transcription_backend() -> None:
    """Checked at runtime by method name, so a renamed method shows here and not as a 500."""
    from django_ag_ui import TranscriptionBackend

    assert isinstance(ScriptedTranscriptionBackend(), TranscriptionBackend)


async def _transcribe(clip: bytes) -> str:
    response = await AsyncClient().post(
        "/agent/transcribe/",
        data={"audio": SimpleUploadedFile("clip.webm", clip, content_type="audio/webm")},
        headers=AUTH,
    )
    assert response.status_code == 200, response.content[:300]
    body: dict[str, Any] = json.loads(response.content)
    return str(body["text"])


async def _seed() -> None:
    user = await get_user_model().objects.acreate(username="demo")
    await Token.objects.acreate(user=user, key="demo-token-not-a-secret")
