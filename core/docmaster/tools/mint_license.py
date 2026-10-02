"""Mint a DocMaster license key.

Dev mode (no vendor key): emits a base64(JSON) development license that the
engine accepts and records as UNSIGNED. Production: pass --private-key to sign
an RS256 JWT with the vendor key (whose public half is compiled into dm-vault).

    python -m docmaster.tools.mint_license --customer ACME --days 365
    python -m docmaster.tools.mint_license --customer ACME --days 365 \
        --private-key vendor_private.pem
"""

from __future__ import annotations

import argparse
import base64
import json
from datetime import datetime, timedelta, timezone


def build_claims(customer: str, days: int, seats: int, features: dict) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "customer_id": customer,
        "seat_max": seats,
        "feature_flags": features,
        "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(days=days)).isoformat(),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=days)).timestamp()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Mint a DocMaster license key")
    parser.add_argument("--customer", required=True)
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--seats", type=int, default=1)
    parser.add_argument("--tier", default="pro", help="tier name recorded in feature_flags")
    parser.add_argument("--insights", action="store_true", help="enable the v1.1 Insights feature flag")
    parser.add_argument("--private-key", help="vendor RS256 private key PEM (production)")
    args = parser.parse_args()

    features = {"tier": args.tier, "insights": bool(args.insights)}
    claims = build_claims(args.customer, args.days, args.seats, features)

    if args.private_key:
        from jose import jwt

        with open(args.private_key, encoding="utf-8") as fh:
            key = fh.read()
        token = jwt.encode(claims, key, algorithm="RS256")
        print(token)
    else:
        blob = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        print(blob)


if __name__ == "__main__":
    main()
