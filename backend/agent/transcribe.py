from __future__ import annotations

from django.core.files.uploadedfile import UploadedFile
from django.http import HttpRequest

# Utterances the scripted model actually answers, so the mic is a way into the
# demo rather than a dead end. Order is part of the contract below: index 0 is
# what an empty clip transcribes to.
PHRASES = (
    "what is on the board?",
    "move standup to Friday at 11:00",
    "book a design sync on Friday at 14:00",
    "switch to the agenda view",
    "show only the Basalt room",
)


class ScriptedTranscriptionBackend:
    """Answers with a phrase chosen by the clip's size, so one clip always gives one phrase.

    Async because the protocol is: a real backend awaits a provider."""

    async def transcribe(self, audio: UploadedFile, *, request: HttpRequest) -> str:
        return PHRASES[(audio.size or 0) % len(PHRASES)]


__all__ = ["PHRASES", "ScriptedTranscriptionBackend"]
