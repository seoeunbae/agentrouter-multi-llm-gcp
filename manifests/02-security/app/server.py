#!/usr/bin/env python3
"""Dynamic Partner API Key Issuer Service.

Issues cryptographically secure partner API keys (`secrets`) and patches the
`partner-api-keys` Kubernetes Secret in the `routing` namespace.

Security controls:
  - Requires `Authorization: Bearer <KEYISSUER_ADMIN_TOKEN>` on `POST /issue`.
  - Uses constant-time token comparison (`hmac.compare_digest`).
  - Uses `secrets` CSPRNG (never `random`).
  - Exposes unauthenticated `GET /healthz` for Kubernetes probes.
"""

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import signal
import ssl
import string
import urllib.request

TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/token"
CA_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
K8S_API = (
    "https://kubernetes.default.svc/api/v1/namespaces/routing/secrets/partner-api-keys"
)

_ID_ALPHABET = string.ascii_lowercase + string.digits


def generate_partner_credentials():
    """Generate a unique client_id and cryptographically strong API key."""
    rand_id = "".join(secrets.choice(_ID_ALPHABET) for _ in range(8))
    client_id = f"partner-{rand_id}"
    secret_part = secrets.token_urlsafe(32)
    api_key = f"pk-{client_id}-{secret_part}"
    return client_id, api_key


def is_authorized(auth_header: str, expected_token: str) -> bool:
    """Validate Bearer token using constant-time comparison."""
    if not expected_token or not auth_header:
        return False
    prefix = "Bearer "
    if not auth_header.startswith(prefix):
        return False
    supplied = auth_header[len(prefix) :].strip()
    return hmac.compare_digest(supplied, expected_token)


def patch_secret(client_id: str, api_key: str) -> int:
    with open(TOKEN_PATH, "r", encoding="utf-8") as f:
        token = f.read().strip()
    ctx = ssl.create_default_context(cafile=CA_PATH)
    payload = json.dumps({"stringData": {client_id: api_key}}).encode("utf-8")
    req = urllib.request.Request(
        K8S_API,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/strategic-merge-patch+json",
            "Accept": "application/json",
        },
        method="PATCH",
    )
    with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
        return resp.status


def make_handler(admin_token: str, patch_fn=patch_secret):
    """Build an HTTP request handler class bound to admin_token and patch_fn."""

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, body: dict):
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # pylint: disable=invalid-name
            if self.path == "/healthz":
                self._send_json(200, {"status": "ok"})
            else:
                self._send_json(404, {"status": "error", "message": "not found"})

        def do_POST(self):  # pylint: disable=invalid-name
            if self.path != "/issue":
                self._send_json(404, {"status": "error", "message": "not found"})
                return

            if not admin_token:
                self._send_json(
                    503,
                    {
                        "status": "error",
                        "message": "KEYISSUER_ADMIN_TOKEN is not configured",
                    },
                )
                return

            if not is_authorized(self.headers.get("Authorization", ""), admin_token):
                self._send_json(
                    401, {"status": "error", "message": "unauthorized"}
                )
                return

            client_id, api_key = generate_partner_credentials()
            try:
                patch_fn(client_id, api_key)
                self._send_json(
                    200,
                    {
                        "status": "success",
                        "client_id": client_id,
                        "api_key": api_key,
                    },
                )
            except Exception as exc:  # pylint: disable=broad-except
                self._send_json(500, {"status": "error", "message": str(exc)})

        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            print(format % args, flush=True)

    return Handler


def main():
    port = int(os.environ.get("PORT", "8080"))
    admin_token = os.environ.get("KEYISSUER_ADMIN_TOKEN", "").strip()
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(admin_token))

    def _shutdown(signum, _frame):
        print(f"Received signal {signum}; shutting down keyissuer...", flush=True)
        server.shutdown()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    print(f"Key issuer listening on port {port}...", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
