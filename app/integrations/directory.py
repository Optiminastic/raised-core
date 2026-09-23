"""Client for id-sync's directory API - the shared company roster.

When id-sync is not configured, the caller falls back to local users only, so
the Users page still works in a bare local setup.
"""

from __future__ import annotations

from dataclasses import dataclass

import requests


@dataclass(frozen=True)
class DirectoryEntry:
    employee_id: str
    employee_code: str | None
    email: str
    name: str | None
    designation: str | None
    department: str | None
    status: str | None
    is_active: bool


class DirectoryClient:
    def __init__(self, base_url: str, secret: str, timeout: float = 10.0) -> None:
        self._base = base_url.rstrip("/")
        self._secret = secret
        self._timeout = timeout

    def list_employees(self) -> list[DirectoryEntry]:
        resp = requests.get(
            f"{self._base}/directory/employees",
            headers={"X-Internal-Secret": self._secret},
            timeout=self._timeout,
        )
        resp.raise_for_status()
        rows = resp.json().get("employees", [])
        return [
            DirectoryEntry(
                employee_id=r["employee_id"],
                employee_code=r.get("employee_code"),
                email=(r.get("email") or "").strip().lower(),
                name=r.get("name"),
                designation=r.get("designation"),
                department=r.get("department"),
                status=r.get("status"),
                is_active=bool(r.get("is_active")),
            )
            for r in rows
            if r.get("email")
        ]
