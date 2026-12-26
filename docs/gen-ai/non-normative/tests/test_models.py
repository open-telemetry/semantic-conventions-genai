"""Tests for the pydantic models in models.py."""

from models import BlobPart, InputMessages


def test_blob_part_keeps_extra_fields():
    document = [
        {
            "role": "user",
            "parts": [{"type": "blob", "modality": "image", "mime_type": "image/png", "detail": "high"}],
        }
    ]

    messages = InputMessages.model_validate(document)

    part = messages.root[0].parts[0]
    assert isinstance(part, BlobPart)
    assert part.detail == "high"
    assert messages.model_dump(mode="json")[0]["parts"][0]["detail"] == "high"
