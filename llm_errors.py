"""Shared provider/ledger error type without creating import cycles."""

class ProviderError(RuntimeError):
    pass
