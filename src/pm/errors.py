"""`InstallError`: the one failure a caller of pm catches, worded for the person who reads it."""

from __future__ import annotations


class InstallError(Exception):
    def __init__(self, subject: str, cause: str, remedy: str = "") -> None:
        super().__init__(f"{subject}: {cause}" + (f"; {remedy}" if remedy else ""))
        self.subject = subject
        self.cause = cause
        self.remedy = remedy
