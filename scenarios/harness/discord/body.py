"""Reading the bodies discord.py sends: JSON, or multipart when files come with it."""

import json
from typing import Any

from aiohttp import BodyPartReader, web

from scenarios.harness.errors import ScenarioHarnessError

MULTIPART_CONTENT_TYPE = "multipart/form-data"
PAYLOAD_JSON_PART = "payload_json"


async def read_payload(request: web.Request) -> tuple[Any, dict[str, bytes]]:
    """The JSON of a body and its files, which discord.py uploads as multipart."""
    if request.content_type != MULTIPART_CONTENT_TYPE:
        return await request.json(), {}
    payload: Any = {}
    files: dict[str, bytes] = {}
    async for part in await request.multipart():
        if not isinstance(part, BodyPartReader):
            raise ScenarioHarnessError("unknown multipart part: a nested multipart")
        if part.name == PAYLOAD_JSON_PART:
            payload = json.loads(await part.text())
        elif part.filename is not None:
            files[part.filename] = bytes(await part.read())
        else:
            raise ScenarioHarnessError(f"unknown multipart part: {part.name}")
    return payload, files
