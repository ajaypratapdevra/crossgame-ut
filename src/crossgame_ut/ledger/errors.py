"""Domain errors. Each carries a stable machine-readable ``code`` and an HTTP status."""

from __future__ import annotations


class LedgerError(Exception):
    code = "ledger_error"
    status = 400

    def __init__(self, message: str = "", **details):
        super().__init__(message or self.code)
        self.details = details


class InvalidRequest(LedgerError):
    code, status = "invalid_request", 422


class NotFound(LedgerError):
    code, status = "not_found", 404


class AlreadyExists(LedgerError):
    code, status = "already_exists", 409


class Unauthorized(LedgerError):
    code, status = "unauthorized", 401


class NotLinked(LedgerError):
    code, status = "not_linked", 403


class InsufficientFunds(LedgerError):
    code, status = "insufficient_funds", 409


class CooldownActive(LedgerError):
    code, status = "cooldown_active", 429


class CapExceeded(LedgerError):
    code, status = "cap_exceeded", 422


class ImportBudgetExceeded(LedgerError):
    code, status = "import_budget_exceeded", 429


class IdempotencyConflict(LedgerError):
    code, status = "idempotency_conflict", 422


class SnapshotRejected(LedgerError):
    code, status = "snapshot_rejected", 409


class IntegrityViolation(LedgerError):
    code, status = "integrity_violation", 500
