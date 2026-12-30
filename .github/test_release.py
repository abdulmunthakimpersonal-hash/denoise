"""Tests release.py with good and bad uploads and a pretend GitHub on this computer. Needs Python 3.12 and openssl.

python .github/test_release.py
"""
import base64
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release  # noqa: E402

REPO, SHA = "someone/denoise", "a" * 40
WORKFLOW = Path(__file__).resolve().parent / "workflows" / "release.yml"


class GitHub:
    """As much of GitHub as release.py uses."""

    def __init__(self):
        self.tags, self.releases, self.upload_at, self.calls, self.next, self.spoil = ["models-1", "v1.0.0"], [], SHA, [], 1, False
        self.releases.append({"id": 0, "tag_name": "models-1", "draft": False, "assets": {}})
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, body=b""):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def any(self):
                url = urlsplit(self.path)
                body = self.rfile.read(int(self.headers["Content-Length"] or 0))
                self.reply(*hub.answer(self.command, url.path, parse_qs(url.query), body, self.headers["Authorization"]))

            do_GET = do_POST = do_PATCH = do_DELETE = any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.at = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, method, path, query, body, who):
        if path.startswith(f"/{REPO}/releases/"):  # the public pages
            assert who is None, "the token was sent to a public page"
            *_, tag, name = path.split("/")
            shown = [r for r in self.releases if not r["draft"]]
            if "/latest/download/" in path:
                shown = [r for r in shown if r.get("latest")]
            else:
                shown = [r for r in shown if r["tag_name"] == tag]
            return (200, shown[0]["assets"][name]) if shown and name in shown[0]["assets"] else (404, b"")
        assert who == "Bearer secret"
        path = path.removeprefix(f"/repos/{REPO}")
        self.calls.append((method, path))
        if path.startswith("/git/matching-refs/tags/"):
            start = path.removeprefix("/git/matching-refs/tags/")
            return 200, [{"ref": f"refs/tags/{t}"} for t in self.tags if t.startswith(start)]
        if path == "/git/matching-refs/heads/upload":
            return 200, [{"ref": "refs/heads/upload", "object": {"sha": self.upload_at}}] if self.upload_at else []
        if path == "/git/refs/heads/upload" and method == "DELETE":
            self.upload_at = None
            return 204, b""
        if path.startswith("/releases/tags/"):
            hit = [r for r in self.releases if r["tag_name"] == path.split("/")[-1] and not r["draft"]]
            return (200, {"id": hit[0]["id"]}) if hit else (404, {"message": "Not Found"})
        if path == "/releases" and method == "GET":
            return 200, [{k: v for k, v in r.items() if k != "assets"} for r in self.releases]
        if path == "/releases" and method == "POST":
            made = json.loads(body) | {"id": self.next, "assets": {}, "upload_url": f"{self.at}/repos/{REPO}/up/{self.next}{{?name,label}}"}
            self.next += 1
            self.releases.append(made)
            return 201, {k: v for k, v in made.items() if k != "assets"}
        one = next(r for r in self.releases if str(r["id"]) == path.split("/")[2])
        if path.startswith("/up/"):
            one["assets"][query["name"][0]] = body[:-1] if self.spoil else body
            return 201, {}
        if path.endswith("/assets"):
            return 200, [{"name": n, "size": len(d), "state": "uploaded", "digest": f"sha256:{hashlib.sha256(d).hexdigest()}"}
                         for n, d in one["assets"].items()]
        if method == "DELETE":
            self.releases.remove(one)
            return 204, b""
        one.update(json.loads(body))
        if one.get("make_latest") == "true":
            for r in self.releases:
                r["latest"] = r is one
        self.tags.append(one["tag_name"])
        return 200, {}


class Key:
    """Signs like Tauri does, with a key made for this test."""

    def __init__(self, folder, number=b"12345678"):
        self.file, self.number = folder / f"{number.hex()}.pem", number
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", self.file], check=True, capture_output=True)
        der = subprocess.run(["openssl", "pkey", "-in", self.file, "-pubout", "-outform", "DER"], check=True, capture_output=True).stdout
        line = base64.b64encode(b"Ed" + number + der[-32:]).decode()
        self.public = base64.b64encode(f"untrusted comment: minisign public key\n{line}\n".encode()).decode()

    def raw(self, data):
        with tempfile.TemporaryDirectory() as t:
            Path(t, "m").write_bytes(data)
            return subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", self.file, "-rawin", "-in", Path(t, "m")], check=True, capture_output=True).stdout

    def sign(self, data, version):
        own, said = self.raw(hashlib.blake2b(data).digest()), "timestamp:1\tfile:x.exe" + (f"\tversion:{version}" if version else "")
        lines = ["untrusted comment: signature from tauri secret key", base64.b64encode(b"ED" + self.number + own).decode(),
                 f"trusted comment: {said}", base64.b64encode(self.raw(own + said.encode())).decode()]
        return base64.b64encode(("\n".join(lines) + "\n").encode()).decode()


class Uploads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = Path(tempfile.mkdtemp(prefix="denoise-key-"))
        cls.key, cls.other = Key(cls.keys), Key(cls.keys, b"87654321")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.keys)

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="denoise-release-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.up, main = self.home / "upload", self.home / "main"
        for folder in (self.up, main):
            (folder / ".github" / "workflows").mkdir(parents=True)
            shutil.copy(WORKFLOW, folder / ".github" / "workflows")
        (self.up / ".git").mkdir()
        (self.up / ".git" / "HEAD").write_text("not looked at")
        (main / "NOTICES.md").write_text("licences")
        self.main, self.hub = main, GitHub()
        self.addCleanup(self.hub.server.server_close)
        self.addCleanup(self.hub.server.shutdown)
        self.models = {"one.onnx": b"1" * 1000, "two.onnx": b"2" * 2000}
        sums = {n: (len(d), hashlib.sha256(d).hexdigest()) for n, d in self.models.items()}
        for name, value in {"UPLOAD": self.up, "MAIN": main, "API": self.hub.at, "SITE": self.hub.at, "REPO": REPO, "SHA": SHA, "KEY": self.key.public,
                            "MODELS": sums, "PATIENCE": 0, "SIZES": release.SIZES | {"exe": (1000, 5000)}}.items():
            self.addCleanup(setattr, release, name, getattr(release, name))
            setattr(release, name, value)
        os.environ["GH_TOKEN"] = "secret"

    def version(self, version="1.1.0", key=None, signed="same", **change):
        """A good upload, except for what a test changes: latest= for parts of latest.json, files= for whole files, after the sums were made."""
        setup, data = f"Denoise_{version}_x64-setup.exe", b"MZ" + b"x" * 2000
        signature = (key or self.key).sign(data, version if signed == "same" else signed)
        latest = {"version": version, "notes": "New", "pub_date": "2026-12-30T18:00:00Z", "platforms": {"windows-x86_64": {
            "signature": signature, "url": f"{self.hub.at}/{REPO}/releases/download/v{version}/{setup}"}}} | change.get("latest", {})
        files = {setup: data, f"{setup}.sig": signature.encode(), "latest.json": json.dumps(latest, indent=1).encode(), "notes.md": b"- New things"} | change.get("before", {})
        files["SHA256SUMS.txt"] = "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in sorted(files.items())).encode()
        self.put(files | change.get("files", {}))
        return setup

    def put(self, files):
        for name, data in files.items():
            (self.up / name).parent.mkdir(parents=True, exist_ok=True)
            (self.up / name).write_bytes(data)

    def run_it(self, job):
        out, code = io.StringIO(), 0
        sys.argv = ["release.py", job]
        with contextlib.redirect_stdout(out):
            try:
                release.main()
            except SystemExit as e:
                code = e.code
        self.said = out.getvalue()
        return code

    def refused(self, why):
        for job in ("check", "publish"):
            self.assertEqual(self.run_it(job), 1, self.said)
            self.assertIn(why, self.said)
            self.assertTrue(self.said.startswith("::error::") and self.said.count("\n") == 1, self.said)
        self.assertEqual([c for c in self.hub.calls if c[0] != "GET"], [], "something was changed on GitHub")
        self.assertEqual(self.hub.upload_at, SHA)

    # ---- good

    def test_a_version(self):
        setup = self.version()
        self.assertEqual(self.run_it("check"), 0, self.said)
        self.assertEqual({m for m, _ in self.hub.calls}, {"GET"})
        self.assertEqual(self.run_it("publish"), 0, self.said)
        made = self.hub.releases[-1]
        self.assertEqual((made["tag_name"], made["draft"], made["prerelease"], made["latest"], made["target_commitish"]), ("v1.1.0", False, False, True, "main"))
        self.assertEqual(set(made["assets"]), {setup, f"{setup}.sig", "latest.json", "notes.md", "SHA256SUMS.txt"})
        self.assertTrue(made["body"].startswith("- New things") and setup in made["body"])
        self.assertIsNone(self.hub.upload_at)
        self.assertIn("is right", self.said)

    def test_the_models(self):
        self.hub.tags, self.hub.releases = [], []
        self.put(self.models)
        self.assertEqual(self.run_it("publish"), 0, self.said)
        made = self.hub.releases[-1]
        self.assertEqual((made["tag_name"], made["draft"], made["prerelease"], made["make_latest"]), ("models-1", False, True, "false"))
        self.assertEqual(set(made["assets"]), {*self.models, "NOTICES.md"})
        self.assertIsNone(self.hub.upload_at)

    def test_a_draft_of_an_earlier_try_is_replaced(self):
        self.version()
        self.hub.releases.append({"id": 99, "tag_name": "v1.1.0", "draft": True, "assets": {}})
        self.assertEqual(self.run_it("publish"), 0, self.said)
        self.assertEqual([r["id"] for r in self.hub.releases if r["tag_name"] == "v1.1.0"], [1])

    def test_a_newer_upload_is_not_deleted(self):
        self.version()
        self.hub.upload_at = "b" * 40
        self.assertEqual(self.run_it("publish"), 0, self.said)
        self.assertEqual(self.hub.upload_at, "b" * 40)

    def test_the_branch_is_gone_already(self):
        self.version()
        self.hub.upload_at = None
        self.assertEqual(self.run_it("publish"), 0, self.said)

    # ---- bad

    def test_damaged_on_the_way_stays_a_draft(self):
        self.version()
        self.hub.spoil = True
        self.assertEqual(self.run_it("publish"), 1)
        self.assertIn("did not arrive", self.said)
        self.assertTrue(self.hub.releases[-1]["draft"])
        self.assertEqual(self.hub.upload_at, SHA)

    def test_nothing(self):
        self.refused("exactly one setup program")

    def test_a_version_that_exists(self):
        self.version("1.0.0")
        self.refused("exists already")

    def test_an_older_version(self):
        self.hub.tags.append("v1.10.0")
        self.version("1.9.0")
        self.refused("is out already")

    def test_without_the_models(self):
        self.hub.releases.clear()
        self.version()
        self.refused("Upload the models first")

    def test_latest_for_another_version(self):
        self.version(latest={"version": "1.2.0"})
        self.refused("latest.json is for version")

    def test_latest_with_another_address(self):
        good = self.key.sign(b"MZ" + b"x" * 2000, "1.1.0")
        self.version(latest={"platforms": {"windows-x86_64": {"signature": good, "url": "https://example.com/Denoise_1.1.0_x64-setup.exe"}}})
        self.refused("latest.json sends the apps to")

    def test_latest_with_another_signature(self):
        self.version()
        latest = json.loads((self.up / "latest.json").read_text())
        latest["platforms"]["windows-x86_64"]["signature"] = self.key.sign(b"MZother", "1.1.0")
        self.version(before={"latest.json": json.dumps(latest).encode()})
        self.refused("is not the one in")

    def test_latest_with_more_in_it(self):
        self.version(latest={"more": 1})
        self.refused("and nothing else")

    def test_latest_is_not_json(self):
        self.version(before={"latest.json": b"{" * 300})
        self.refused("cannot be read")

    def test_signed_with_another_key(self):
        self.version(key=self.other)
        self.refused("another key")

    def test_signed_for_another_version(self):
        self.version(signed="1.0.0")
        self.refused("signed for version")

    def test_signed_without_a_version(self):
        self.version(signed=None)
        self.refused("signed for version None")

    def test_changed_after_signing(self):
        self.version(before={"Denoise_1.1.0_x64-setup.exe": b"MZ" + b"y" * 2000})
        self.refused("does not fit the setup program")

    def test_a_signature_that_is_none(self):
        text = base64.b64encode(b"hello\n" * 60).decode()
        setup = "Denoise_1.1.0_x64-setup.exe"
        self.version(before={f"{setup}.sig": text.encode()}, latest={"platforms": {"windows-x86_64": {
            "signature": text, "url": f"{self.hub.at}/{REPO}/releases/download/v1.1.0/{setup}"}}})
        self.refused("not a signature from Tauri")

    def test_line_endings_changed_by_git(self):
        self.version()
        self.put({"notes.md": b"- New\r\n more\r\n"})
        self.refused("line endings by git")

    def test_a_missing_file(self):
        self.version()
        (self.up / "notes.md").unlink()
        self.refused("missing: notes.md")

    def test_an_unexpected_file(self):
        self.version()
        self.put({"docs/secret.txt": b"x"})
        self.refused("do not belong here: 'docs/secret.txt'")

    def test_two_setup_programs(self):
        self.version()
        self.put({"Denoise_1.2.0_x64-setup.exe": b"MZ"})
        self.refused("exactly one setup program")

    def test_a_name_that_wants_to_be_a_command(self):
        self.version()
        self.put({"$(touch owned) `id` %0A;x.txt": b"x"})
        self.refused("do not belong here")
        self.assertFalse(Path("owned").exists())

    def test_too_small_and_too_large(self):
        self.version(files={"Denoise_1.1.0_x64-setup.exe": b"MZ"})
        self.refused("would make sense")
        self.version(files={"Denoise_1.1.0_x64-setup.exe": b"MZ" + b"x" * 9000})
        self.refused("would make sense")

    def test_not_a_program(self):
        self.version(before={"Denoise_1.1.0_x64-setup.exe": b"PK" + b"x" * 2000})
        self.refused("not a Windows program")

    def test_a_workflow_that_is_not_ours(self):
        self.version()
        self.put({release.WORKFLOW: b"on: push"})
        self.refused("not the one on main")

    def test_without_the_workflow(self):
        self.version()
        (self.up / release.WORKFLOW).unlink()
        self.refused(f"missing: {release.WORKFLOW}")

    def test_a_link(self):
        self.version()
        try:
            (self.up / "link").symlink_to(self.home)
        except OSError:
            self.skipTest("this computer does not allow links")
        self.refused("not a normal file")

    def test_models_again(self):
        self.put(self.models)
        self.refused("never replaced")

    def test_a_wrong_model(self):
        self.hub.tags = []
        self.put(self.models | {"one.onnx": b"3" * 1000})
        self.refused("checksum is different")

    def test_a_model_and_a_version_together(self):
        self.version()
        self.put(self.models)
        self.refused("do not belong here")


if __name__ == "__main__":
    unittest.main()
