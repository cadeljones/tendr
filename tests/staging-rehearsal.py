"""Run a synthetic, isolated staging upload/restart and paired restore rehearsal."""

import hashlib
import http.client
import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.error import HTTPError
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class Stage:
    def __init__(self):
        self.project = f"tendr-stage-rehearse-{uuid4().hex[:10]}"
        http_port, storage_port = available_port(), available_port()
        self.origin = f"http://localhost:{http_port}"
        self.env = os.environ | {
            "TENDR_STAGE_PROJECT": self.project,
            "TENDR_HTTP_PORT": str(http_port),
            "TENDR_STORAGE_PORT": str(storage_port),
            "TENDR_BROWSER_ORIGINS": self.origin,
            "TENDR_S3_PUBLIC_ENDPOINT": f"http://localhost:{storage_port}",
        }

    def stage(self, *args):
        subprocess.run(["./scripts/staging", *args], cwd=ROOT, env=self.env, check=True)

    def compose(self, *args, check=True, **kwargs):
        return subprocess.run(
            [
                "docker",
                "compose",
                "-p",
                self.project,
                "-f",
                "compose.yaml",
                "-f",
                "compose.staging.yaml",
                "--profile",
                "test",
                *args,
            ],
            cwd=ROOT,
            env=self.env,
            check=check,
            **kwargs,
        )

    def operator(self, *args):
        return self.compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "seed",
            "uv",
            "run",
            "--no-sync",
            "python",
            "-m",
            "tendr.cli",
            *args,
            capture_output=True,
            text=True,
        ).stdout.strip()


class Api:
    def __init__(self, origin):
        self.origin = origin
        self.cookies = http.cookiejar.CookieJar()
        self.http = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies)
        )
        self.csrf = ""

    def call(self, path, data=None):
        headers = (
            {}
            if data is None
            else {"Content-Type": "application/json", "X-CSRF-Token": self.csrf}
        )
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(f"{self.origin}/api{path}", body, headers)
        with self.http.open(request, timeout=10) as response:
            return json.load(response), response.headers

    def login(self, role):
        session, _ = self.call("/auth/login", credentials(role, f"{role}-demo-2026!"))
        self.csrf = session["csrfToken"]

    def expect_denied(self, path, data=None):
        try:
            self.call(path, data)
        except HTTPError as error:
            assert error.code == 401, (error.code, path)
        else:
            raise AssertionError(
                f"Restored authentication unexpectedly succeeded: {path}"
            )


def credentials(username, password):
    return {"username": username, "password": password}


REPLICAS = {
    "tendr-ingress-api:8000": "api",
    "tendr-ingress-api-replica:8000": "api-replica",
}


def verify_ingress(stage):
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            f"{stage.project}_default",
            "-v",
            f"{stage.project}_tailscale-ingress:/run/tendr-tailnet:ro",
            "-v",
            f"{Path(__file__).resolve()}:/app/rehearsal.py:ro",
            "--entrypoint",
            "python",
            "tendr-backend:local",
            "/app/rehearsal.py",
            "verify-ingress",
            stage.env["TENDR_HTTP_PORT"],
        ],
        check=True,
    )
    print(
        "Both replicas shared IP limits; Unix ingress kept clients distinct and TCP spoofing failed",
        flush=True,
    )


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect("/run/tendr-tailnet/http.sock")


def attempt(connection, forwarded, supplied_client_ip=None):
    headers = {
        "Content-Type": "application/json",
        "X-Forwarded-For": forwarded,
        "X-Tendr-Client-IP": supplied_client_ip or forwarded,
        "Tailscale-User-Login": "forged@example.test",
    }
    connection.request(
        "POST",
        "/api/auth/login",
        json.dumps(credentials(uuid4().hex, "incorrect")),
        headers,
    )
    response = connection.getresponse()
    response.read()
    connection.close()
    return response.status, response.getheader("X-Tendr-Replica")


def verify_ingress_in_container(port):
    def tcp():
        return http.client.HTTPConnection("staging-gateway", port, timeout=10)

    def tailnet():
        return UnixHTTP("staging-gateway", timeout=10)

    first, second = "100.64.0.10", "100.64.0.11"
    seen = set()
    for index in range(30):
        status, replica = attempt(tailnet(), first)
        assert status == 401, ("Unix ingress", index, status)
        seen.add(replica)
    assert seen == REPLICAS.keys(), seen
    assert attempt(tailnet(), first, supplied_client_ip=second)[0] == 429
    assert attempt(tailnet(), second, supplied_client_ip=first)[0] == 401
    for index in range(30):
        assert attempt(tcp(), f"192.0.2.{index + 1}")[0] == 401, ("TCP ingress", index)
    assert attempt(tcp(), second)[0] == 429
    assert (
        attempt(http.client.HTTPConnection("api", 8000, timeout=10), second)[0] == 429
    )
    assert attempt(tailnet(), second)[0] == 401


def upload_part(provider, upload, part, contents):
    signed, _ = provider.call(f"/uploads/{upload}/parts", {"partNumber": part})
    request = urllib.request.Request(signed["url"], contents, method="PUT")
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200


def playable_digest(triage, attachment):
    signed, _ = triage.call(f"/attachments/{attachment}/playback")
    with urllib.request.urlopen(signed["url"], timeout=20) as response:
        assert (
            response.status == 200
            and response.headers.get_content_type() == "video/mp4"
        )
        return hashlib.sha256(response.read()).hexdigest()


def wait_for_media(triage, report):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        case, _ = triage.call(f"/triage/{report}")
        status = case["attachments"][0]["status"]
        if status == "ready":
            return case
        if status in {"failed", "abandoned"}:
            raise RuntimeError(f"Staging media reached {status}")
        time.sleep(0.25)
    raise TimeoutError("Staging media did not become ready")


def rehearse(source, restored, snapshot):
    source.stage("up")
    source.compose("build", "e2e")
    fixture = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "cat",
            "tendr-e2e:local",
            "/tests/demo.mp4",
        ]
    )
    provider = Api(source.origin)
    triage = Api(source.origin)
    provider.login("provider")
    triage.login("triager")
    replicas = {provider.call("/health")[1]["X-Tendr-Replica"] for _ in range(4)}
    assert replicas == REPLICAS.keys(), replicas
    print("Both API replicas handled requests", flush=True)
    verify_ingress(source)

    upload, headers = provider.call(
        "/uploads",
        {
            "patientId": "demo-patient",
            "filename": "staging.mp4",
            "contentType": "video/mp4",
            "size": len(fixture),
        },
    )
    first_replica = REPLICAS[headers["X-Tendr-Replica"]]
    upload_id, size = upload["id"], upload["partSize"]
    assert len(fixture) > size
    upload_part(provider, upload_id, 1, fixture[:size])
    source.compose("stop", first_replica, "worker")
    progress, headers = provider.call(f"/uploads/{upload_id}")
    assert [part["partNumber"] for part in progress["completedParts"]] == [1]
    assert REPLICAS[headers["X-Tendr-Replica"]] != first_replica
    for offset in range(size, len(fixture), size):
        upload_part(
            provider, upload_id, offset // size + 1, fixture[offset : offset + size]
        )
    provider.call(f"/uploads/{upload_id}/complete", {})
    case, _ = provider.call(
        "/reports",
        {
            "idempotencyKey": str(uuid4()),
            "patientId": "demo-patient",
            "observations": "Synthetic staging restore rehearsal",
            "vitals": {"pulse": 75, "bloodPressure": "120/80"},
            "attachmentIds": [upload_id],
        },
    )
    assert case["attachments"][0]["status"] == "pending"
    source.compose("start", first_replica, "worker")
    case = wait_for_media(triage, case["id"])
    triage.call(
        f"/triage/{case['id']}/review",
        {"version": case["version"], "readyAttachmentIds": [upload_id]},
    )
    digest = playable_digest(triage, upload_id)
    print(
        "Another API resumed the upload; the restarted worker processed pending media",
        flush=True,
    )

    accounts = {
        username: source.operator(
            "issue-temporary", username, "--role", "provider", "--office", "demo-office"
        )
        for username in ("snapshot-permanent", "snapshot-setup", "snapshot-unused")
    }
    permanent = "snapshot-password-2026!"
    signed_in, setup = Api(source.origin), Api(source.origin)
    for client, username in (
        (signed_in, "snapshot-permanent"),
        (setup, "snapshot-setup"),
    ):
        session, _ = client.call(
            "/auth/login", credentials(username, accounts[username])
        )
        assert session["setupRequired"]
        client.csrf = session["csrfToken"]
    signed_in.call("/auth/password", {"password": permanent})
    source.stage("backup", snapshot)
    source.operator("revoke", "snapshot-permanent")
    replacement = source.operator("issue-temporary", "snapshot-unused")
    restored.stage("restore", snapshot)
    restored.stage("up")
    for original in (triage, signed_in, setup):
        restored_client = Api(restored.origin)
        assert len(original.cookies) == 1
        for cookie in original.cookies:
            restored_client.cookies.set_cookie(cookie)
        restored_client.expect_denied("/auth/session")
        if original is setup:
            restored_client.csrf = setup.csrf
            restored_client.expect_denied("/auth/password", {"password": permanent})
    attempts = [
        *accounts.items(),
        ("snapshot-permanent", permanent),
        ("snapshot-unused", replacement),
    ]
    for username, secret in attempts:
        Api(restored.origin).expect_denied("/auth/login", credentials(username, secret))
    print(
        "Restored neither old sessions nor permanent or temporary credentials",
        flush=True,
    )
    restored_triage = Api(restored.origin)
    restored_triage.login("triager")
    recovered, _ = restored_triage.call(f"/triage/{case['id']}")
    assert recovered["observations"] == case["observations"]
    assert recovered["reviewedVersion"] == case["version"]
    assert playable_digest(restored_triage, upload_id) == digest
    print(
        "Restored the reviewed case and byte-identical playable media in a fresh project",
        flush=True,
    )


if __name__ == "__main__":
    if sys.argv[1:2] == ["verify-ingress"]:
        verify_ingress_in_container(int(sys.argv[2]))
        raise SystemExit
    source, restored = Stage(), Stage()
    try:
        with tempfile.TemporaryDirectory(prefix="tendr-staging-") as directory:
            rehearse(source, restored, str(Path(directory) / "snapshot"))
    finally:
        for project in (source, restored):
            project.compose("down", "--volumes", "--remove-orphans", check=False)
