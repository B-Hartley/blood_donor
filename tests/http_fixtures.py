"""In-memory HTTP responses shared by the client and action tests."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock


class Response:
    """Model aiohttp body streaming and release without opening a connection."""

    def __init__(self, data=None, *, status=200):
        self.status = status
        self.content_type = "application/json"
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.read = AsyncMock(return_value=body)
        self.content = SimpleNamespace(iter_chunked=self._chunks)
        self.released = False

    async def _chunks(self, size):
        body = await self.read()
        for offset in range(0, len(body), size):
            yield body[offset : offset + size]

    def release(self):
        self.released = True
