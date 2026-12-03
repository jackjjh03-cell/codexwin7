"""Prepare explicitly attached material for a general chat."""

import base64
import json

COUNT_LIMIT = 8
BYTE_LIMIT = 20 * 1024 * 1024
TEXT_LIMIT = 256 * 1024


def attachment_parts(paths):
    if len(paths) > COUNT_LIMIT:
        raise ValueError("Attach up to {} files.".format(COUNT_LIMIT))
    remaining = BYTE_LIMIT
    text_remaining = TEXT_LIMIT
    parts = []
    for path in paths:
        if not path.is_file():
            raise ValueError("{} is unavailable.".format(path.name))
        with path.open("rb") as file:
            data = file.read(remaining + 1)
        if len(data) > remaining:
            raise ValueError("Attachments must total 20 MiB or less.")
        remaining -= len(data)
        mime = image_type(data)
        if mime:
            parts.append({"type": "input_image", "detail": "auto", "image_url": data_url(mime, data)})
        elif data.startswith(b"%PDF-"):
            parts.append({"type": "input_file", "filename": path.name,
                          "file_data": data_url("application/pdf", data)})
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ValueError("{} must be a supported image, PDF, or UTF-8 text file.".format(path.name)) from None
            if "\x00" in text:
                raise ValueError("{} contains unsupported binary data.".format(path.name))
            text_remaining -= len(data)
            if text_remaining < 0:
                raise ValueError("Text attachments must total 256 KiB or less.")
            contents = {"filename": path.name, "text": text}
            parts.append({"type": "input_text", "text": json.dumps(contents, ensure_ascii=True)})
    return parts


def image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def data_url(mime, data):
    return "data:{};base64,{}".format(mime, base64.b64encode(data).decode("ascii"))
