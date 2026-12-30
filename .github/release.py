"""Checks what was pushed to the branch "upload" and makes a release of it. Used by workflows/release.yml.

python3 release.py check      only looks. Needs no right to change anything
python3 release.py publish    looks again, makes the release and deletes the branch

Expects the pushed branch in the folder "upload" and the branch main in the folder "main". Everything in "upload" is
data: no name and no text from it is ever run, or handed to a shell.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

UPLOAD, MAIN = Path("upload"), Path("main")
API, SITE = os.environ.get("GITHUB_API_URL", ""), os.environ.get("GITHUB_SERVER_URL", "")
REPO, SHA = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_SHA", "")
WORKFLOW, NOTICES, SUMS = ".github/workflows/release.yml", "NOTICES.md", "SHA256SUMS.txt"

# The public half of the key that signs updates, the same as in every installed Denoise.
KEY = ("dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDhFMjhBNDVCOTMzODc5NjEKUldSaGVUaVRXNlFvampxTHY5STVEUWZ2NjRT"
       "bTlmTHBkN0ZGdFpzSTFBU3BzVU1GNmplNFgyYS8K")

# What every installed Denoise fetches from here, with the sizes and checksums it expects (app/models.json there).
MODELS_TAG = "models-1"
MODELS = {
    "dpdfnet8_48khz_hr_side_by_side.onnx":
        (14763062, "6c332cd3554eabc402e781da708b8247b994e38d805cb36a0e59e870c0d4b1ed"),
    "smule-renaissance-small.onnx":
        (42895216, "eddf5dcc6be30fd19122e9ff5aa6a77d95daa15d36f89dffdb4f566d94d14eb0"),
}

SETUP = re.compile(r"Denoise_((?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2})_x64-setup\.exe")
# Smallest and largest size that makes sense, in bytes. GitHub takes no file over 100 MB from git.
SIZES = {"exe": (10_000_000, 100_000_000), "sig": (200, 2_000), "latest.json": (200, 100_000), "notes.md": (10, 50_000),
         SUMS: (200, 2_000)}

FOOTER = """

---

**Windows 10 or 11:** get `{setup}`. You do not need the other files; Denoise uses those itself to update.
Windows does not know the maker of this program yet, so it warns you the first time: choose *More info*, then *Run anyway*.

If you already have Denoise, this version comes to you by itself.
"""
MODEL_NOTES = """Two AI models that Denoise gets by itself. **You do not have to download anything here.** The app is on
[the page of the latest release]({site}/{repo}/releases/latest).

| File | Made from | Licence | What was changed |
|---|---|---|---|
| `dpdfnet8_48khz_hr_side_by_side.onnx` | [DPDFNet8, 48 kHz](https://huggingface.co/Ceva-IP/DPDFNet) by Ceva | Apache-2.0 | \
The network was rewritten to work on several passages at once. The trained numbers are the same |
| `smule-renaissance-small.onnx` | [Smule Renaissance Small](https://huggingface.co/smulelabs/Smule-Renaissance-Small) by \
Smule Labs | MIT | Converted from PyTorch to ONNX, and it calculates in single instead of half precision |

`NOTICES.md` has the texts of both licences.
"""


class Refused(Exception):
    """Something is wrong with the upload. The message is for the owner."""


def need(ok, text):
    if not ok:
        raise Refused(text)


# ---------------------------------------------------------------- what was pushed

def pushed():
    """Every file in the upload by its path. Links and other oddities are refused, so nothing outside can be read."""
    found = {}
    for folder, folders, names in os.walk(UPLOAD):
        if Path(folder) == UPLOAD and ".git" in folders:
            folders.remove(".git")
        for name in [*folders, *names]:
            path = Path(folder, name)
            need(not path.is_symlink() and (path.is_file() or path.is_dir()), f"{path.as_posix()!a} is not a normal file.")
            if path.is_file():
                found[path.relative_to(UPLOAD).as_posix()] = path
    return found


def exactly(found, wanted):
    extra, lost = sorted(set(found) - wanted), sorted(wanted - set(found))
    need(not extra, f"These files do not belong here: {', '.join(map(ascii, extra[:10]))}")
    need(not lost, f"These files are missing: {', '.join(lost)}")


def ed25519(key, message, signature):
    with tempfile.TemporaryDirectory() as t:
        for name, data in (("key", bytes.fromhex("302a300506032b6570032100") + key), ("message", message), ("signature", signature)):
            Path(t, name).write_bytes(data)
        run = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-keyform", "DER", "-inkey", "key", "-rawin", "-in", "message",
                              "-sigfile", "signature"], cwd=t, capture_output=True)
    return run.returncode == 0


def signed_for(data, text):
    """Checks a signature the way the installed apps do and returns the version it was made for."""
    try:
        key = base64.b64decode(base64.b64decode(KEY).decode().splitlines()[1])
        _, own, comment, whole = base64.b64decode(text, validate=True).decode().splitlines()
        own, whole = base64.b64decode(own, validate=True), base64.b64decode(whole, validate=True)
        need(len(own) == 74 and own[:2] == b"ED" and len(whole) == 64 and comment.startswith("trusted comment: "), "")
    except (ValueError, Refused):
        raise Refused("The .sig file is not a signature from Tauri.") from None
    need(own[2:10] == key[2:10], "The setup program was signed with another key than the one the installed apps trust.")
    comment = comment.removeprefix("trusted comment: ")
    need(ed25519(key[10:], hashlib.blake2b(data).digest(), own[10:]) and ed25519(key[10:], own[10:] + comment.encode(), whole),
         "The signature does not fit the setup program: one of them changed after signing.")
    return next((f.removeprefix("version:") for f in comment.split("\t") if f.startswith("version:")), None)


def version_upload(found):
    setups = [m for m in map(SETUP.fullmatch, found) if m]
    need(len(setups) == 1, "There has to be exactly one setup program, named like Denoise_1.2.3_x64-setup.exe, or the two models "
                           f"and nothing else. Found: {', '.join(map(ascii, sorted(found)[:10])) or 'nothing'}")
    setup, version = setups[0][0], setups[0][1]
    tag, sig = f"v{version}", f"{setup}.sig"
    exactly(found, {setup, sig, "latest.json", "notes.md", SUMS, WORKFLOW})
    for name, limits in ((setup, SIZES["exe"]), (sig, SIZES["sig"]), *((n, SIZES[n]) for n in ("latest.json", "notes.md", SUMS))):
        size = found[name].stat().st_size
        need(limits[0] <= size <= limits[1], f"{name} has {size:,} bytes. Between {limits[0]:,} and {limits[1]:,} would make sense.")
    files = {n: found[n].read_bytes() for n in (setup, sig, "latest.json", "notes.md", SUMS)}
    need(files[setup][:2] == b"MZ", f"{setup} is not a Windows program.")

    try:
        lines = [re.fullmatch(r"([0-9a-f]{64})  (\S+)", line) for line in files[SUMS].decode().splitlines()]
        notes, signature = files["notes.md"].decode().strip(), files[sig].decode("ascii").strip()
        latest = json.loads(files["latest.json"].decode())
    except ValueError as e:
        raise Refused(f"A text file cannot be read: {e}") from None
    need(all(lines), f"{SUMS} has a line that is not a checksum.")
    sums = {m[2]: m[1] for m in lines}
    need(len(sums) == len(lines) and set(sums) == set(files) - {SUMS}, f"{SUMS} has to name every other file once.")
    for name, told in sums.items():
        need(hashlib.sha256(files[name]).hexdigest() == told, f"{name} does not have the checksum in {SUMS}. Was it changed on the way, "
                                                              "for example its line endings by git?")
    need(notes, "notes.md is empty.")

    need(isinstance(latest, dict) and set(latest) == {"version", "notes", "pub_date", "platforms"} and isinstance(latest["notes"], str)
         and re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z", str(latest["pub_date"])),
         "latest.json needs a version, notes, pub_date and platforms, and nothing else.")
    need(latest["version"] == version, f"latest.json is for version {latest['version']!a}, the setup program for {version}.")
    platforms = latest["platforms"]
    need(isinstance(platforms, dict) and set(platforms) == {"windows-x86_64"} and isinstance(platforms["windows-x86_64"], dict)
         and set(platforms["windows-x86_64"]) == {"signature", "url"}, "latest.json has to name windows-x86_64 only, with a signature and a url.")
    told, address = platforms["windows-x86_64"], f"{SITE}/{REPO}/releases/download/{tag}/{setup}"
    need(told["url"] == address, f"latest.json sends the apps to {told['url']!a}. It has to be {address}")
    need(told["signature"] == signature, f"The signature in latest.json is not the one in {sig}.")
    need((made_for := signed_for(files[setup], signature)) == version, f"The setup program is signed for version {made_for!a}, not {version}.")

    old = [t["ref"].removeprefix("refs/tags/v") for t in api("GET", "/git/matching-refs/tags/v?per_page=100")]
    number = lambda v: tuple(map(int, v.split(".")))  # noqa: E731
    newest = max((v for v in old if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v)), key=number, default=None)
    need(version not in old, f"Version {version} exists already. Give the next one a higher number.")
    need(newest is None or number(version) > number(newest), f"Version {newest} is out already, so nobody would get {version}. Use a higher number.")
    need(there(MODELS_TAG), f"There is no release {MODELS_TAG} yet, and new installations need it. Upload the models first.")
    return tag, f"Denoise {version}", notes + FOOTER.format(setup=setup), files


def models_upload(found):
    exactly(found, {*MODELS, WORKFLOW})
    files = {}
    for name, (size, told) in MODELS.items():
        need(found[name].stat().st_size == size, f"{name} has {found[name].stat().st_size:,} bytes, and the apps expect {size:,}.")
        files[name] = found[name].read_bytes()
        need(hashlib.sha256(files[name]).hexdigest() == told, f"{name} is not the file the apps expect: its checksum is different.")
    need((MAIN / NOTICES).is_file(), f"{NOTICES} is missing on main. The licences of the models have to go with them.")
    files[NOTICES] = (MAIN / NOTICES).read_bytes()
    need(not api("GET", f"/git/matching-refs/tags/{MODELS_TAG}"), f"{MODELS_TAG} exists already. Installed apps rely on it, so it is never replaced.")
    return MODELS_TAG, "AI models, fetched by the app", MODEL_NOTES.format(site=SITE, repo=REPO), files


def check():
    """What is to be released: tag, title, text and files."""
    found = pushed()
    ours, theirs = ((p.read_bytes().replace(b"\r\n", b"\n") if p.is_file() else None) for p in (MAIN / WORKFLOW, found.get(WORKFLOW, UPLOAD / "-")))
    need(theirs is None or ours == theirs, f"{WORKFLOW} is not the one on main. Take it from there again.")
    made = models_upload(found) if set(MODELS) & set(found) else version_upload(found)
    print(f"{made[0]} can be released:")
    for name, data in made[3].items():
        print(f"  {len(data):>11,} bytes  {name}")
    return made


# ---------------------------------------------------------------- GitHub

def api(method, path, body=None, kind="application/json"):
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
    url = path if path.startswith("https://") or path.startswith(API) else f"{API}/repos/{REPO}{path}"
    ask = urllib.request.Request(url, data, {"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json",
                                             "X-GitHub-Api-Version": "2022-11-28", "Content-Type": kind}, method=method)
    with urllib.request.urlopen(ask, timeout=600) as answer:
        text = answer.read()
    return json.loads(text) if text else None


def there(tag):
    """The release with this tag, if everybody can see it."""
    try:
        return api("GET", f"/releases/tags/{tag}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        return None


def right(asset, data):
    return (asset["state"] == "uploaded" and asset["size"] == len(data)
            and asset.get("digest") in (None, f"sha256:{hashlib.sha256(data).hexdigest()}"))


def public(path):
    """What anybody gets from the release page, or None."""
    try:
        with urllib.request.urlopen(f"{SITE}/{REPO}/releases/{path}", timeout=600) as answer:
            return answer.read()
    except urllib.error.URLError:
        return None


def publish():
    tag, title, text, files = check()
    models = tag == MODELS_TAG
    for old in api("GET", "/releases?per_page=100"):
        if old["draft"] and old["tag_name"] == tag:  # left behind by a run that was cut off. Nobody has seen it
            api("DELETE", f"/releases/{old['id']}")
    # The tag has to be on main. On the upload itself it would keep the setup program in the history for good.
    draft = api("POST", "/releases", {"tag_name": tag, "target_commitish": "main", "name": title, "body": text, "draft": True, "prerelease": models})
    for name, data in files.items():
        api("POST", f"{draft['upload_url'].split('{')[0]}?name={quote(name)}", data, "application/octet-stream")
    arrived = {a["name"]: a for a in api("GET", f"/releases/{draft['id']}/assets?per_page=100")}
    need(set(arrived) == set(files) and all(right(arrived[n], d) for n, d in files.items()),
         "The files did not arrive as they should. Nothing was published. Click \"Re-run failed jobs\".")
    api("PATCH", f"/releases/{draft['id']}", {"draft": False, "prerelease": models, "make_latest": "false" if models else "true"})
    print(f"Published: {SITE}/{REPO}/releases/tag/{tag}")

    if any(b["ref"] == "refs/heads/upload" and b["object"]["sha"] == SHA for b in api("GET", "/git/matching-refs/heads/upload")):
        # with another commit on it, something new was pushed meanwhile
        api("DELETE", "/git/refs/heads/upload")

    wanted = {f"download/{tag}/{n}": d for n, d in files.items()} | ({} if models else {"latest/download/latest.json": files["latest.json"]})
    for wait in (0, 5, 10, 20, 40, 60):  # the public addresses can be a little behind
        time.sleep(wait * PATIENCE)
        wanted = {path: data for path, data in wanted.items() if public(path) != data}
        if not wanted:
            return print("Every file can be downloaded and is right.")
    raise Refused(f"{tag} is published, but these addresses do not give the right file yet: {', '.join(wanted)}. Look at the release page.")


PATIENCE = 1


def main():
    job = {"check": check, "publish": publish}.get(sys.argv[1] if len(sys.argv) == 2 else "")
    if not job:
        sys.exit(__doc__)
    try:
        job()
    except (Refused, urllib.error.URLError) as e:
        text = f"GitHub said no: {e} ({e.url}) {e.read(500).decode(errors='replace')}" if isinstance(e, urllib.error.HTTPError) else str(e)
        print("::error::" + text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))  # one line, so no text can pose as a command
        sys.exit(1)


if __name__ == "__main__":
    main()
