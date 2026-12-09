"""Provider-neutral result and error types for publishing adapters."""
from dataclasses import dataclass
from typing import Protocol


class PublishingError(RuntimeError):
    """A sanitized, definite platform or local validation failure."""


class OutcomeUnknown(PublishingError):
    """A request may have succeeded and must be reconciled before replay."""


@dataclass(frozen=True)
class UploadProgress:
    state: str
    next_offset: int | None = None
    remote_id: str | None = None


class ResumablePublishingAdapter(Protocol):
    def start_upload(self, access_token: str, account_id: str, size: int, metadata: dict) -> str: ...
    def upload_chunk(self, access_token: str, session_url: str, account_id: str, data: bytes, offset: int, total: int) -> UploadProgress: ...
    def reconcile_upload(self, access_token: str, session_url: str, account_id: str, total: int) -> UploadProgress: ...
    def reconcile_publication(self, access_token: str, account_id: str, remote_id: str) -> dict: ...
