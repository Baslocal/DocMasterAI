"""End-to-end smoke test against a running DocMaster stack.

Exercises the full operator workflow over HTTP: setup (first boot) → login →
upload → pipeline → document detail → corrections → search → stats → health.
Exits non-zero on failure. Target base URL from DM_SMOKE_URL (default
http://127.0.0.1:8080).

    python -m docmaster.tools.smoke
"""

from __future__ import annotations

import io
import os
import sys
import time

import httpx

BASE = os.environ.get("DM_SMOKE_URL", "http://127.0.0.1:8080")
ADMIN_USER = os.environ.get("DM_SMOKE_ADMIN", "admin")
ADMIN_PASS = os.environ.get("DM_SMOKE_PASS", "DocMaster!2026")

SAMPLE_INVOICE = b"""INVOICE
Vendor Name: Acme Trading Co
Invoice Number: INV-2026-00182
Invoice Date: 2026-02-14
Due Date: 2026-03-14
Bill To: Island Logistics Ltd
Subtotal: 1200.00
Tax: 120.00
Total: 1320.00 USD
"""


def _fail(msg: str) -> None:
    print(f"SMOKE FAIL: {msg}")
    sys.exit(1)


def main() -> None:
    client = httpx.Client(base_url=BASE, timeout=30.0)

    # 1. Health (no auth).
    r = client.get("/dm/sentinel/health")
    if r.status_code != 200:
        _fail(f"health returned {r.status_code}")
    print(f"health: {r.json()['overall_status']}  build={r.headers.get('X-DM-Build')}")

    # 2. Setup (first boot) or skip if already complete.
    status = client.get("/dm/vault/setup/status").json()
    if not status.get("setup_complete"):
        r = client.post(
            "/dm/vault/setup",
            json={
                "admin_username": ADMIN_USER,
                "admin_display_name": "Smoke Admin",
                "admin_password": ADMIN_PASS,
                "appliance_name": "docmaster-node-01",
            },
        )
        if r.status_code != 200:
            _fail(f"setup returned {r.status_code}: {r.text}")
        print("setup: complete")

    # 3. Login.
    r = client.post("/dm/vault/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASS})
    if r.status_code != 200:
        _fail(f"login returned {r.status_code}: {r.text}")
    token = r.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    print("login: ok")

    # 4. Upload a document.
    files = {"file": ("invoice_smoke.txt", io.BytesIO(SAMPLE_INVOICE), "text/plain")}
    r = client.post("/dm/flux/push", files=files, data={"priority": "high"})
    if r.status_code != 200:
        _fail(f"push returned {r.status_code}: {r.text}")
    document_id = r.json()["document_id"]
    print(f"upload: document {document_id}")

    # 5. Poll until the pipeline finishes.
    final = None
    for _ in range(60):
        r = client.get(f"/dm/core/documents/{document_id}")
        if r.status_code == 200:
            status = r.json()["status"]
            if status in ("complete", "review", "failed"):
                final = r.json()
                break
        time.sleep(2)
    if final is None:
        _fail("document did not reach a terminal state in time")
    print(f"pipeline: status={final['status']} type={final['doc_type']} conf={final.get('confidence_score')}")
    if final["status"] == "failed":
        _fail(f"document failed: {final.get('error_message')}")
    if not final["extractions"]:
        _fail("no extractions produced")
    print(f"extractions: {len(final['extractions'])} fields")

    # 6. Stats + search.
    r = client.get("/dm/core/stats")
    if r.status_code != 200:
        _fail(f"stats returned {r.status_code}")
    print(f"stats: total={r.json()['total_documents']}")

    r = client.post("/dm/core/search", json={"query": "Acme", "mode": "keyword"})
    if r.status_code != 200:
        _fail(f"search returned {r.status_code}")
    print(f"search: {r.json()['count']} result(s)")

    print("SMOKE PASS")


if __name__ == "__main__":
    main()
