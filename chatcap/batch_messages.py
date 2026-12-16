"""Textual messages used for batch-worker to TUI communication."""

from __future__ import annotations

from textual.message import Message


class BatchMessage(Message):
    """A new chat message from any stream."""

    def __init__(self, msg: dict) -> None:
        self.msg = msg
        super().__init__()


class BatchURLStatus(Message):
    """URL status update."""

    def __init__(self, url: str, status: str) -> None:
        self.url = url
        self.status = status
        super().__init__()


class BatchError(Message):
    """Error from a worker."""

    def __init__(self, text: str) -> None:
        self.text = text
        super().__init__()
