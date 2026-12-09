#!/usr/bin/env python3
"""Capture the real, qualified Android app; no product/fixture/browser injection."""
import hashlib
import json
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
import zlib

REPOSITORY = "mohamedshawky-collab/moo"
NATIVE_COMMIT = "6e1190d53ef40dd9748974d9b84749ebb4b1379c"
RELEASE_BRANCH = "codex/market-android-free-update-20261209-8aebad885126"
CAPTURE_REF = "refs/heads/capture/market-play-20261209-8aebad885126"
CAPTURE_FILES = {".github/workflows/android-store-capture.yml", "tools/captureMarketStoreAndroid.py"}
RUN_ID, ARTIFACT_ID = 48224560695, 16247910351
ZIP_SHA = "de16c947c62778a1da48137db05dacf2499f6b2723204b571eb18de9f2c3ab5a"
ZIP_BYTES = 5225862
APK_ENTRY = "outputs/apk/debug/app-debug.apk"
APK_SHA = "8e680c64acf6491aec1a101a877d889d27d97a4b8c59cc42c9bb9a6d06875359"
APK_BYTES = 2809773
PACKAGE = "branded.m8c95ddccb53d4a7aa246efe1a4c9dd2b.bsmproperties"
ORIGIN = "https://bsm-properties.com"
PUBLIC_RELEASE_RECEIPT = {
    "schema": "bsm.market.ui-public.v1",
    "releaseId": "MARKET-CARD-ACCOUNT-MENU-20261209-8aebad885126",
    "sourceRevision": "0e48476d32e0680217df353c74e27148907dc03c",
    "sourceDigest": "ba78b15aac15ea0ea7acd1118450d97b8271cb2f0cd6a32ca3020ed8ac6de3c8",
}
DEPLOYMENT_RECEIPT = {
    "checkpointId": "6b18f73ff10ffc43695b40d6",
    "deploymentGit": "bffd9e33021e3e71b8417bc3f9625d67bceda0fa",
    "publishedAt": "2026-12-09T06:45:20.026713Z",
    "providerLastDeployedAt": "2026-12-09T06:45:47.845000",
    "previewStatus": "ready",
    "rootBeforeObservationAt": "2026-12-09T08:06:05Z",
    "newerUndeployedEvidenceCheckpoint": "6b190c9d629f763cd11ee9b6",
}
WIDTH, HEIGHT, DENSITY = 1080, 1920, 440
DISPLAY_PROFILES = {
    "phone": {"densityDpi": 440, "listingGroup": "phone"},
    "tablet-600dp": {"densityDpi": 288, "listingGroup": "seven_inch_tablet"},
    "tablet-800dp": {"densityDpi": 216, "listingGroup": "ten_inch_tablet"},
}
REMAINING_CAPTURE_SHOTS = (
    "en-browse", "en-project", "en-bsm-client", "ar-home", "ar-bsm-client", "fr-home", "fr-bsm-client",
    "tablet-600dp-en-home", "tablet-600dp-en-browse", "tablet-600dp-en-project",
    "tablet-800dp-en-home", "tablet-800dp-en-browse", "tablet-800dp-en-project",
)
OUT, WORK = Path("capture-output"), Path("capture-work")
APK = WORK / "app-debug-qualified-6e1190d5.apk"
PUBLIC_REF = re.compile(r"\bBSM\s*[-–—]\s*\d{4}\s*[-–—]\s*\d{3,}\b", re.I)
HOME_BODY = {
    "en": "Considered steps for business professionals",
    "ar": "خطوات مدروسة، لعالم أعمال المحترفين",
    "fr": "Des étapes réfléchies pour les professionnels",
}
DETAIL_LABEL = {"en": "Project details", "ar": "تفاصيل المشروع", "fr": "Détails du projet"}
# Exact detail h1 observed in the real qualified app; the listing-card title differs.
PROJECT_HEADING = "Fitted ladies’ salon for sale in Ajman for AED 55,000"
NAV = {
    "en": (("Projects",), ("Services",), ("Business valuation", "Valuation"),
           ("Business consultations", "Advice"), ("Sell your business", "Sell business")),
    "ar": (("المشاريع",), ("الخدمات",), ("تقييم الأعمال",), ("استشارات",), ("بيع مشروعك",)),
    "fr": (("Projets",), ("Services",), ("Évaluation d’entreprise", "Estimer"),
           ("Consultations", "Conseils"), ("Vendre votre entreprise", "Vendre")),
}
ERRORS = ("BSM MARKET could not connect", "تعذر الاتصال بـ BSM MARKET",
          "Could not reach the account service", "Service de compte indisponible",
          "Web page not available", "net::ERR_", "Verify you are human", "Just a moment...")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def save(name, value):
    OUT.mkdir(exist_ok=True)
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def command(args, timeout=30, binary=False):
    result = subprocess.run(args, capture_output=True, timeout=timeout, check=True)
    return result.stdout if binary else result.stdout.decode("utf-8", errors="replace").strip()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


HTTP = urllib.request.build_opener(NoRedirect)


def request_once(url, headers=None, limit=4_000_000):
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with HTTP.open(request, timeout=40) as response:
            data = response.read(limit + 1)
            require(len(data) <= limit, "Response exceeded its expected size bound")
            return data, None
    except urllib.error.HTTPError as error:
        if error.code in (301, 302, 303, 307, 308):
            return None, urllib.parse.urljoin(url, error.headers.get("Location", ""))
        raise RuntimeError(f"HTTP {error.code} from {urllib.parse.urlsplit(url).hostname}") from None


def public_download(url, allowed_host, limit):
    for _ in range(5):
        parsed = urllib.parse.urlsplit(url)
        require(parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in (None, 443) and allowed_host(parsed.hostname or ""),
                "Unexpected download origin")
        data, redirect = request_once(url, {"Cache-Control": "no-cache"}, limit)
        if redirect is None:
            return data, url
        url = redirect
    raise RuntimeError("Too many redirects")


def github_json(endpoint):
    token = os.environ.get("GH_TOKEN", "")
    require(bool(token), "The read-only GitHub Actions token is required for artifact retrieval")
    data, redirect = request_once("https://api.github.com/" + endpoint, {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "BSM-MARKET-qualified-native-capture",
    })
    require(redirect is None, "GitHub metadata unexpectedly redirected")
    return json.loads(data)


def configuration():
    revision = os.environ.get("BSM_CAPTURE_FRONTEND_REVISION", "")
    project_path = os.environ.get("BSM_CAPTURE_PROJECT_PATH", "")
    require(re.fullmatch(r"[a-f0-9]{40}", revision) is not None,
            "Set the approved, published frontend sourceRevision before pushing the capture branch")
    require(re.fullmatch(r"/project/[A-Za-z0-9][A-Za-z0-9._~-]{0,100}", project_path) is not None,
            "Set the currently observed canonical public /project/... path before pushing")
    require(os.environ.get("GITHUB_REPOSITORY") == REPOSITORY
            and os.environ.get("GITHUB_REF") == CAPTURE_REF, "Capture must run only on its isolated branch")
    return revision, project_path


def frontend_release_receipt(expected):
    # Root read this exact public document through authorized connected Chrome and
    # matched the official deployment receipt. This function is NOT a live fetch.
    # Automated canonical HTTP was rejected upstream (run 48248160937); no bypass,
    # alternate host or fabricated live-verification claim is used for raw drafts.
    require(PUBLIC_RELEASE_RECEIPT["sourceRevision"] == expected,
            "Configured frontend revision differs from the pinned root-browser receipt")
    data = json.dumps(PUBLIC_RELEASE_RECEIPT, sort_keys=True, separators=(",", ":")).encode()
    return {"document": dict(PUBLIC_RELEASE_RECEIPT), "receiptDocumentSha256": sha(data),
            "provenance": "root_authorized_connected_chrome_public_release_receipt",
            "officialDeploymentReceipt": dict(DEPLOYMENT_RECEIPT), "automaticLiveFetchPerformed": False,
            "url": ORIGIN + "/.well-known/bsm-market-ui-release.json"}


def external_release_acceptance():
    return {"mode": "external_root_browser_and_official_provider_verification",
            "beforeCapture": "PENDING", "afterCapture": "PENDING", "acceptance": "PENDING",
            "requirement": "Root must attach actual before/after canonical browser JSON and official deployment identity matching the pinned receipt, then approve raw images; runner receipt equality is not live verification."}


def prepare():
    revision, project_path = configuration()
    selected = select_capture_shots(capture_shots(project_path, os.environ.get("BSM_CAPTURE_REVIEW_LOCALES", "true").lower() == "true"))[0]
    command(["git", "merge-base", "--is-ancestor", NATIVE_COMMIT, "HEAD"])
    changed = set(command(["git", "diff", "--name-only", NATIVE_COMMIT, "HEAD"]).splitlines())
    require(changed == CAPTURE_FILES, "Capture branch differs from qualified native source outside the two capture files")
    release_ref = github_json(f"repos/{REPOSITORY}/git/ref/heads/{RELEASE_BRANCH}")
    require(release_ref.get("object", {}).get("sha") == NATIVE_COMMIT, "The release branch no longer has the immutable qualified head")
    run = github_json(f"repos/{REPOSITORY}/actions/runs/{RUN_ID}")
    require(run.get("head_sha") == NATIVE_COMMIT and run.get("head_branch") == RELEASE_BRANCH
            and run.get("event") == "push" and run.get("status") == "completed"
            and run.get("conclusion") == "success", "Qualified run identity/result mismatch")
    artifact = github_json(f"repos/{REPOSITORY}/actions/artifacts/{ARTIFACT_ID}")
    require(artifact.get("id") == ARTIFACT_ID and artifact.get("name") == "market-android-qualification"
            and artifact.get("size_in_bytes") == ZIP_BYTES and artifact.get("digest") == "sha256:" + ZIP_SHA
            and artifact.get("expired") is False
            and artifact.get("workflow_run", {}).get("id") == RUN_ID
            and artifact.get("workflow_run", {}).get("head_sha") == NATIVE_COMMIT,
            "Qualified artifact metadata mismatch or artifact expired")
    token = os.environ["GH_TOKEN"]
    raw, redirect = request_once(
        f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts/{ARTIFACT_ID}/zip",
        {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "BSM-MARKET-qualified-native-capture"},
        ZIP_BYTES)
    if redirect:
        # Never forward GitHub authorization to the signed artifact-storage URL.
        raw, _ = public_download(redirect, lambda host: any(
            host == suffix or host.endswith("." + suffix)
            for suffix in ("blob.core.windows.net", "actions.githubusercontent.com", "githubusercontent.com")),
            ZIP_BYTES)
    require(len(raw) == ZIP_BYTES and sha(raw) == ZIP_SHA, "Downloaded ZIP bytes/digest mismatch")
    WORK.mkdir(exist_ok=True)
    archive = WORK / "qualified-build.zip"
    archive.write_bytes(raw)
    with zipfile.ZipFile(archive) as bundle:
        require(bundle.getinfo(APK_ENTRY).file_size == APK_BYTES, "Unexpected qualified APK entry size")
        apk = bundle.read(APK_ENTRY)
    require(len(apk) == APK_BYTES and sha(apk) == APK_SHA, "Qualified APK bytes/digest mismatch")
    APK.write_bytes(apk)
    receipt = frontend_release_receipt(revision)
    save("input-evidence.json", {
        "repository": REPOSITORY, "captureCommit": command(["git", "rev-parse", "HEAD"]),
        "nativeCommit": NATIVE_COMMIT, "releaseBranchUnchanged": True, "captureOnlyFiles": sorted(changed),
        "qualifiedRunId": RUN_ID, "qualifiedArtifactId": ARTIFACT_ID,
        "zipBytes": ZIP_BYTES, "zipSha256": ZIP_SHA, "apkBytes": APK_BYTES, "apkSha256": APK_SHA,
        "apkVariant": "qualified-debug", "projectPath": project_path, "frontend": receipt,
        "selectedShot": selected[0], "selectedShotDefinition": list(selected),
        "captureIsolation": "one selected shot per fresh emulator",
        "externalLiveIdentityVerification": external_release_acceptance(),
        "preparedAt": now(), "publication": "not_performed",
    })
    print("Verified isolated capture source, qualified APK and pinned external receipt. Live before/after identity acceptance remains PENDING.", flush=True)


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def nodes_from(xml):
    root = ET.fromstring(xml)
    nodes = []
    for index, node in enumerate(root.iter("node")):
        bounds = [int(value) for value in re.findall(r"-?\d+", node.get("bounds", ""))]
        nodes.append({"nodeIndex": index, "text": node.get("text", ""),
                      "contentDescription": node.get("content-desc", ""),
                      "resourceId": node.get("resource-id", ""), "class": node.get("class", ""),
                      "package": node.get("package", ""), "clickable": node.get("clickable") == "true",
                      "enabled": node.get("enabled") == "true", "visibleToUser": node.get("visible-to-user"),
                      "bounds": bounds if len(bounds) == 4 else None})
    return nodes


def visible(node):
    bounds = node["bounds"]
    return bool(bounds and node["visibleToUser"] != "false"
                and 0 <= bounds[0] < bounds[2] <= WIDTH and 0 <= bounds[1] < bounds[3] <= HEIGHT)


def has_label(node, label):
    return normalize(label) in (normalize(node["text"]), normalize(node["contentDescription"]))


def browse_landmarks(nodes):
    app_nodes = [node for node in nodes if node["package"] == PACKAGE and visible(node)]
    filters = [node for node in app_nodes if node["clickable"] and node["enabled"]
               and has_label(node, "Filter results")]
    references = [(node, match.group(0)) for node in app_nodes
                  if (match := PUBLIC_REF.search(node["text"] + " " + node["contentDescription"]))]
    return filters, references


def browse_scroll_gesture(nodes, count):
    """Bound real swipes to the app viewport; keep the results control beside the first card."""
    if count >= 8:
        return None
    filters, references = browse_landmarks(nodes)
    if filters and references:
        return None
    views = [node for node in nodes if node["package"] == PACKAGE and visible(node)
             and node["class"] == "android.webkit.WebView"]
    if not views:
        return None
    x0, y0, x1, y1 = views[0]["bounds"]
    x, start_y = (x0 + x1) // 2, min(y1 - 100, int(HEIGHT * 0.67))
    if filters:
        # Stop once the real results control is near the top; do not scroll it away
        # while waiting for the first card/reference to load below it.
        distance = min(420, filters[0]["bounds"][1] - max(y0 + 100, 200))
        if distance < 60:
            return None
        end_y, reason = start_y - distance, "bring observed Filter results and first card into view"
    elif references:
        # A small reversal recovers the immediately preceding results toolbar if overshot.
        start_y, end_y, reason = max(y0 + 140, 480), max(y0 + 140, 480) + 240, "recover results toolbar above observed card"
    else:
        end_y, reason = start_y - 420, "seek actual results toolbar below browse hero/search"
    if not (y0 + 40 <= min(start_y, end_y) < max(start_y, end_y) <= y1 - 80):
        return None
    return {"coordinates": [x, start_y, x, end_y, 650], "reason": reason,
            "observedFilterBounds": filters[0]["bounds"] if filters else None,
            "observedReference": references[0][1] if references else None}


def bottom_controls(nodes, language):
    # Exact labels on separate interactive nodes; text in a paragraph/ancestor is not a tab.
    controls = []
    for alternatives in NAV[language]:
        matches = [node for node in nodes if node["package"] == PACKAGE and visible(node)
                   and node["clickable"] and node["enabled"] and node["bounds"][1] >= HEIGHT * 0.70
                   and any(has_label(node, label) for label in alternatives)]
        if len(matches) != 1:
            return None, "each bottom tab needs one distinct visible, enabled, clickable node"
        controls.append(matches[0])
    if len({node["nodeIndex"] for node in controls}) != 5:
        return None, "the five tab labels do not identify five separate controls"
    rectangles = [node["bounds"] for node in controls]
    ordered = sorted(rectangles, key=lambda bounds: bounds[0])
    if any(not (40 <= x1 - x0 <= WIDTH * 0.30 and 48 <= y1 - y0 <= HEIGHT * 0.18)
           for x0, y0, x1, y1 in rectangles):
        return None, "bottom control dimensions are inconsistent with the tab bar"
    if (max(bounds[1] for bounds in rectangles) - min(bounds[1] for bounds in rectangles) > 20
            or max(bounds[3] for bounds in rectangles) - min(bounds[3] for bounds in rectangles) > 20
            or ordered[0][0] > WIDTH * 0.12 or ordered[-1][2] < WIDTH * 0.88
            or any(left[2] > right[0] or right[0] - left[2] > WIDTH * 0.12
                   for left, right in zip(ordered, ordered[1:]))):
        return None, "five controls are not a distinct consistent bottom row"
    expected_order = list(reversed(rectangles)) if language == "ar" else rectangles
    if ordered != expected_order:
        return None, "bottom control order differs from the localized source navigation"
    return controls, "five distinct visible interactive bottom controls verified"


def readiness(nodes, kind, language, project_path):
    app_nodes = [node for node in nodes if node["package"] == PACKAGE and visible(node)]
    all_text = " ".join(node["text"] + " " + node["contentDescription"] for node in app_nodes)
    text = normalize(all_text)
    for error in ERRORS:
        if normalize(error) in text:
            return False, "visible connection/service/challenge error", {}
    if not any(node["class"] == "android.webkit.WebView" for node in app_nodes):
        return False, "real app WebView is not visible", {}
    controls, reason = bottom_controls(app_nodes, language)
    if controls is None:
        return False, reason, {}
    if any(node["class"].endswith("ProgressBar") and node["bounds"]
           and node["bounds"][3] - node["bounds"][1] <= 12
           and node["bounds"][2] - node["bounds"][0] >= WIDTH / 2
           and node["bounds"][1] < 160 for node in nodes):
        return False, "Android loading indicator is visible", {}
    landmarks = []
    if kind == "account":
        email = {"en": "Email address", "ar": "البريد الإلكتروني", "fr": "Adresse e-mail"}[language]
        password = {"en": "Password", "ar": "كلمة المرور", "fr": "Mot de passe"}[language]
        landmarks = ["BSM Client", email, password]
        ready = all(any(has_label(node, label) for node in app_nodes) for label in landmarks)
    elif kind == "browse":
        filters, references = browse_landmarks(app_nodes)
        landmarks = ["Filter results"] + ([references[0][1]] if references else [])
        ready = len(filters) == 1 and bool(references)
    elif kind == "project":
        # This route must identify the requested record AND the detail-only toolbar.
        # A browse card containing a public reference alone cannot satisfy this.
        landmarks = [project_path.rsplit("/", 1)[1], DETAIL_LABEL[language], PROJECT_HEADING]
        ready = all(any(has_label(node, label) for node in app_nodes) for label in landmarks)
    elif kind == "services":
        landmarks = ["Business services with BSM"]
        ready = any(has_label(node, landmarks[0]) for node in app_nodes)
    else:
        landmarks = [HOME_BODY[language]]
        ready = any(has_label(node, landmarks[0]) for node in app_nodes)
    proof = {"bottomControls": controls, "routeLandmarks": landmarks}
    return ready, "expected route content is visible" if ready else "route content has not appeared", proof


def png_dimensions(data):
    require(data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24, "screencap did not produce a PNG")
    return struct.unpack(">II", data[16:24])


def decoded_pixels(data):
    """Decode bounded, non-interlaced 8-bit RGB/RGBA screencap PNGs without extra packages."""
    require(png_dimensions(data) == (WIDTH, HEIGHT), "Unexpected comparison frame size")
    offset, compressed, channels, ended = 8, bytearray(), None, False
    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        end = offset + 8 + length
        require(end + 4 <= len(data), "Truncated comparison PNG chunk")
        payload = data[offset + 8:end]
        require(zlib.crc32(kind + payload) & 0xffffffff == struct.unpack(">I", data[end:end + 4])[0],
                "Comparison PNG checksum mismatch")
        if kind == b"IHDR":
            require(length == 13, "Invalid comparison PNG header")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            require((width, height) == (WIDTH, HEIGHT) and depth == 8 and color in (2, 6)
                    and compression == filtering == interlace == 0, "Unsupported screencap PNG pixel format")
            channels = 3 if color == 2 else 4
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            ended = True
            break
        offset = end + 4
    require(channels is not None and ended, "Incomplete comparison PNG")
    stride = WIDTH * channels
    expected = (stride + 1) * HEIGHT
    decoder = zlib.decompressobj()
    raw = decoder.decompress(compressed, expected + 1)
    require(len(raw) == expected and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
            "Comparison PNG decompressed size mismatch")
    previous, rows = bytearray(stride), []
    for y in range(HEIGHT):
        start = y * (stride + 1)
        method, row = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        require(0 <= method <= 4, "Unsupported comparison PNG row filter")
        if method:
            for x in range(stride):
                left = row[x - channels] if x >= channels else 0
                up, upper_left = previous[x], previous[x - channels] if x >= channels else 0
                if method == 1:
                    predictor = left
                elif method == 2:
                    predictor = up
                elif method == 3:
                    predictor = (left + up) // 2
                else:
                    p = left + up - upper_left
                    distances = (abs(p - left), abs(p - up), abs(p - upper_left))
                    predictor = (left, up, upper_left)[distances.index(min(distances))]
                row[x] = (row[x] + predictor) & 255
        rows.append(row)
        previous = row
    return channels, rows


def capture_png_file(adb, name, record):
    """Capture raw PNG bytes through a unique guest file, with bounded liveness probes."""
    nonce = os.urandom(16).hex()
    remote = "/sdcard/bsm-store-pixels-" + nonce + ".png"
    local = OUT / (name + ".transport-" + nonce + ".png")
    sample = {"method": "shell_screencap_then_adb_pull", "at": now(),
              "remotePath": remote, "rawPng": local.name, "stages": [], "status": "pending"}
    record.setdefault("pixelCaptureTransport", []).append(sample)
    sample_started = time.monotonic()

    def stage(label, *args, timeout, marker=None):
        item = {"stage": label, "at": now(), "timeoutSeconds": timeout}
        sample["stages"].append(item)
        started = time.monotonic()
        try:
            result = adb(*args, timeout=timeout)
            require(marker is None or result == marker, "Unexpected guest liveness marker: " + label)
            item["status"] = "passed"
            return result
        except Exception as error:
            item.update({"status": "failed", "errorType": type(error).__name__, "error": str(error)})
            raise
        finally:
            item["elapsedSeconds"] = round(time.monotonic() - started, 3)

    before_ok, original_error = False, None
    try:
        stage("guest_echo_before", "shell", "echo", "BSM_CAPTURE_BEFORE", timeout=5, marker="BSM_CAPTURE_BEFORE")
        before_ok = True
        stage("guest_screencap_file", "shell", "screencap", "-p", remote, timeout=25)
        stage("adb_pull", "pull", remote, str(local), timeout=10)
        data = local.read_bytes()
        validation_started = time.monotonic()
        decoded_pixels(data)  # Full CRC/decompression/filter validation; the pulled bytes remain untouched.
        sample.update({"status": "captured", "bytes": len(data), "sha256": sha(data),
                       "fullPngDecodeVerified": True,
                       "validationElapsedSeconds": round(time.monotonic() - validation_started, 3)})
        return data
    except BaseException as error:
        original_error = error
        sample.update({"status": "failed", "errorType": type(error).__name__, "error": str(error)})
        raise
    finally:
        try:
            if before_ok:
                try:
                    stage("guest_echo_after", "shell", "echo", "BSM_CAPTURE_AFTER", timeout=5, marker="BSM_CAPTURE_AFTER")
                except Exception as error:
                    sample["status"] = "failed"
                    record["guestLivenessFailed"] = True
                    if original_error is None:
                        raise
            else:
                record["guestLivenessFailed"] = True
                sample["subsequentGuestCallsSkipped"] = True
        finally:
            sample["elapsedSeconds"] = round(time.monotonic() - sample_started, 3)


class BoundedCrashLog:
    """Read only the crash buffer before launch; stop at 90 seconds or 256 KiB."""
    def __init__(self, serial, path):
        self.path = path
        self.stop_event = threading.Event()
        self.process = None
        self.thread = None
        self.report = {"file": path.name, "buffer": "crash", "startedAt": now(),
                       "maxSeconds": 90, "maxBytes": 256 * 1024, "status": "starting"}
        self.started = time.monotonic()
        try:
            self.process = subprocess.Popen(
                ["adb", "-s", serial, "logcat", "-b", "crash", "-v", "threadtime", "-T", "1"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.thread = threading.Thread(target=self._collect, daemon=True)
            self.thread.start()
        except Exception as error:
            self.report.update({"status": "unavailable", "errorType": type(error).__name__})
            self._stop_child()

    def _stop_child(self):
        if self.process is None:
            return
        try:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=2)
            self.report["childReturnCode"] = self.process.poll()
        except Exception as error:
            self.report["cleanupErrorType"] = type(error).__name__
        finally:
            self.report["childStopped"] = self.process.poll() is not None

    def _collect(self):
        total, reason = 0, "capture_finished"
        try:
            with self.path.open("wb") as output:
                while not self.stop_event.is_set():
                    remaining = self.report["maxSeconds"] - (time.monotonic() - self.started)
                    if remaining <= 0:
                        reason = "time_limit"
                        break
                    readable, _, _ = select.select([self.process.stdout], [], [], min(0.25, remaining))
                    if not readable:
                        continue
                    chunk = os.read(self.process.stdout.fileno(), min(8192, self.report["maxBytes"] - total))
                    if not chunk:
                        reason = "stream_ended"
                        break
                    output.write(chunk)
                    total += len(chunk)
                    if total >= self.report["maxBytes"]:
                        reason = "byte_limit"
                        break
            self.report["status"] = "collected"
        except Exception as error:
            self.report.update({"status": "unavailable", "errorType": type(error).__name__})
        finally:
            self._stop_child()
            if self.process.stdout:
                self.process.stdout.close()
            self.report.update({"bytes": total, "stopReason": reason,
                                "elapsedSeconds": round(time.monotonic() - self.started, 3)})

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                self._stop_child()
                self.thread.join(timeout=1)
            self.report["readerStopped"] = not self.thread.is_alive()


def comparison_masks(nodes):
    # Only the source's small animated header logo link and the observed SystemUI clock.
    # Ambiguous/missing bounds mean no exclusion, never an expanded header/body mask.
    logos = [node for node in nodes if node["package"] == PACKAGE and visible(node)
             and node["clickable"] and node["enabled"] and has_label(node, "BSM MARKET")
             and 40 <= node["bounds"][1] < node["bounds"][3] <= 360
             and 60 <= node["bounds"][2] - node["bounds"][0] <= 220
             and 60 <= node["bounds"][3] - node["bounds"][1] <= 220
             and 0.80 <= (node["bounds"][2] - node["bounds"][0]) /
                 (node["bounds"][3] - node["bounds"][1]) <= 1.25]
    clocks = [node for node in nodes if node["package"] == "com.android.systemui" and visible(node)
              and node["resourceId"] == "com.android.systemui:id/clock"
              and node["bounds"][3] <= 120 and node["bounds"][2] - node["bounds"][0] <= 260]
    masks = []
    for kind, matches in (("animated_header_logo_link", logos), ("system_status_clock", clocks)):
        if len(matches) == 1:
            masks.append({"kind": kind, "bounds": matches[0]["bounds"],
                          "nodeIndex": matches[0]["nodeIndex"], "resourceId": matches[0]["resourceId"]})
    return masks


def comparison_signature(data, nodes):
    channels, rows = decoded_pixels(data)
    masks = comparison_masks(nodes)
    rectangles = sorted(mask["bounds"] for mask in masks)
    digest = hashlib.sha256(json.dumps({"channels": channels, "excludedRectangles": rectangles}, sort_keys=True).encode())
    for y, row in enumerate(rows):
        intervals = sorted((x0, x1) for x0, y0, x1, y1 in rectangles if y0 <= y < y1)
        start = 0
        for x0, x1 in intervals:
            if x0 > start:
                digest.update(row[start * channels:x0 * channels])
            start = max(start, x1)
        digest.update(row[start * channels:])
    return digest.hexdigest(), masks


def capture_shots(project_path, review_locales):
    shots = [
        ("en-home", "home", "en", "/", "phone"),
        ("en-browse", "browse", "en", "/?all=1", "phone"),
        ("en-project", "project", "en", project_path, "phone"),
        ("en-services", "services", "en", "/services", "phone"),
        ("en-bsm-client", "account", "en", "/account?lang=en", "phone"),
    ]
    if review_locales:
        shots += [("ar-home", "home", "ar", "/ar", "phone"),
                  ("ar-bsm-client", "account", "ar", "/account?lang=ar", "phone"),
                  ("fr-home", "home", "fr", "/fr", "phone"),
                  ("fr-bsm-client", "account", "fr", "/account?lang=fr", "phone")]
    for profile in ("tablet-600dp", "tablet-800dp"):
        shots += [(profile + "-en-" + kind, kind, "en", path, profile)
                  for kind, path in (("home", "/"), ("browse", "/?all=1"), ("project", project_path))]
    return shots


def select_capture_shots(shots):
    selected = os.environ.get("BSM_CAPTURE_SHOT", "")
    require(selected in REMAINING_CAPTURE_SHOTS, "Select exactly one of the thirteen remaining capture names")
    matches = [shot for shot in shots if shot[0] == selected]
    require(len(matches) == 1, "Selected shot must match exactly one existing fifteen-shot route/profile definition")
    return matches


def host_memory_process_snapshot(tracked=None):
    """Read only bounded resource fields; never process args, environment or general logs."""
    snapshot = {"at": now(), "hostMemory": {}, "processes": [], "trackedEmulators": [], "cgroups": {}}
    try:
        allowed = {"MemTotal", "MemAvailable", "MemFree", "SwapTotal", "SwapFree"}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in allowed:
                snapshot["hostMemory"][key] = value.strip()
    except OSError as error:
        snapshot["hostMemoryUnavailable"] = type(error).__name__
    group_paths = set((tracked or {}).get("cgroups", {}))
    try:
        entries = sorted((path for path in Path("/proc").iterdir() if path.name.isdigit()),
                         key=lambda path: int(path.name))[:2048]
    except OSError as error:
        entries = []
        snapshot["processEnumerationUnavailable"] = type(error).__name__
    for entry in entries:
        try:
            name = (entry / "comm").read_text().strip()
            if not (name.startswith("qemu-system") or name in ("emulator", "adb")):
                continue
            stat_tail = (entry / "stat").read_text().rpartition(")")[2].split()
            process = {"pid": int(entry.name), "name": name, "startTimeTicks": stat_tail[19]}
            for line in (entry / "status").read_text().splitlines():
                key, _, value = line.partition(":")
                if key in ("State", "VmRSS", "VmHWM", "VmSize", "Threads"):
                    process[key] = value.strip()
            for line in (entry / "cgroup").read_text().splitlines():
                if line.startswith("0::"):
                    relative = line[3:]
                    if relative.startswith("/") and ".." not in Path(relative).parts:
                        process["cgroupV2"] = relative
                        group_paths.add(relative)
            snapshot["processes"].append(process)
            if len(snapshot["processes"]) >= 8:
                break
        except (OSError, IndexError):
            continue
    current = {row["pid"]: row for row in snapshot["processes"]}
    for row in (tracked or {}).get("processes", []):
        if row["name"].startswith("qemu-system") or row["name"] == "emulator":
            actual = current.get(row["pid"])
            snapshot["trackedEmulators"].append({"pid": row["pid"], "expectedStartTimeTicks": row["startTimeTicks"],
                "pidPathPresent": Path("/proc", str(row["pid"])).exists(),
                "sameProcessStillPresent": bool(actual and actual["startTimeTicks"] == row["startTimeTicks"])})
    for relative in sorted(group_paths)[:8]:
        values = {}
        for name in ("memory.current", "memory.max", "memory.peak", "memory.events", "memory.events.local"):
            try:
                values[name] = (Path("/sys/fs/cgroup") / relative.lstrip("/") / name).read_text()[:2000].strip()
            except OSError as error:
                values[name] = {"unavailable": type(error).__name__}
        snapshot["cgroups"][relative] = values
    return snapshot


def emulator_exit_kernel_diagnostic(since):
    # Read only matching emulator/QEMU OOM or segfault entries; no sudo or general log dump.
    pattern = r"(?i)((out of memory|oom-kill|killed process|segfault).*(qemu|emulator)|(qemu|emulator).*(out of memory|oom-kill|killed process|segfault))"
    try:
        result = subprocess.run(["journalctl", "--kernel", "--boot", "--no-pager", "--quiet", "--lines=40",
                                 "--output=short-iso", "--since=" + since, "--grep=" + pattern],
                                capture_output=True, text=True, timeout=5, check=False)
        return {"source": "accessible kernel journal, matching emulator/QEMU OOM/segfault lines only",
                "returnCode": result.returncode, "matchingLines": result.stdout[-16000:],
                "diagnosticStderr": result.stderr[-1000:], "scopeSince": since,
                "attribution": "Cgroup oom_kill increments alone do not identify the victim; use kernel victim PID for attribution."}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"unavailable": type(error).__name__, "scopeSince": since}


def capture():
    revision, project_path = configuration()
    shots = select_capture_shots(capture_shots(project_path, os.environ.get("BSM_CAPTURE_REVIEW_LOCALES", "true").lower() == "true"))
    require(APK.exists() and sha(APK.read_bytes()) == APK_SHA, "Prepared qualified APK changed or is missing")
    inputs = json.loads((OUT / "input-evidence.json").read_text(encoding="utf-8"))
    require(inputs["frontend"]["document"] == frontend_release_receipt(revision)["document"]
            and inputs["projectPath"] == project_path and inputs["nativeCommit"] == NATIVE_COMMIT,
            "Capture configuration differs from verified preparation")
    require(inputs.get("selectedShot") == shots[0][0] and inputs.get("selectedShotDefinition") == list(shots[0]),
            "Selected shot differs from verified preparation")
    devices = [line.split()[0] for line in command(["adb", "devices"]).splitlines()[1:]
               if re.fullmatch(r"emulator-\d+\s+device", line.strip())]
    require(len(devices) == 1, "Exactly one fresh emulator is required; physical devices are never selected")
    serial = devices[0]

    def adb(*args, binary=False, timeout=25):
        return command(["adb", "-s", serial, *args], timeout=timeout, binary=binary)

    require(adb("shell", "getprop", "ro.kernel.qemu") == "1"
            and adb("shell", "getprop", "ro.build.version.sdk") == "35", "Expected temporary API-35 emulator")
    require(not adb("shell", "pm", "list", "packages", PACKAGE),
            "Use a fresh emulator; do not replace an existing app installation")
    physical_size_readback = adb("shell", "wm", "size")
    physical_sizes = re.findall(r"Physical size:\s*(\d+)x(\d+)", physical_size_readback)
    require(physical_sizes and tuple(map(int, physical_sizes[-1])) == (WIDTH, HEIGHT)
            and "Override size:" not in physical_size_readback,
            "Expected physical 1080x1920 AVD without a display-size override")
    adb("shell", "wm", "density", str(DENSITY))
    adb("shell", "settings", "put", "system", "accelerometer_rotation", "0")
    adb("shell", "settings", "put", "system", "user_rotation", "0")
    adb("shell", "settings", "put", "system", "screen_off_timeout", "1800000")
    adb("install", str(APK), timeout=90)
    package_dump = adb("shell", "dumpsys", "package", PACKAGE)
    require(re.search(r"\bversionCode=105592229\b", package_dump)
            and re.search(r"\bversionName=3\.0\.3\b", package_dump), "Installed APK version identity mismatch")
    environment = {
        "serial": serial, "api": 35, "package": PACKAGE, "versionCode": 105592229, "versionName": "3.0.3",
        "physicalPixels": [WIDTH, HEIGHT], "physicalSizeReadback": physical_size_readback,
        "displaySizeOverrideApplied": False, "avdProfile": "pixel_2", "displayProfiles": {},
        "buildFingerprint": adb("shell", "getprop", "ro.build.fingerprint"),
        "webViewProvider": [line for line in adb("shell", "dumpsys", "webviewupdate").splitlines()
                            if "Current WebView package" in line],
        "nativeMarkerSource": "unchanged qualified MainActivity", "browserOrJavascriptInjection": False,
        "systemBarsModified": False, "imagePixelsEdited": False,
    }
    diagnostic_since = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    host_before = host_memory_process_snapshot()
    evidence = {"inputs": inputs, "environment": environment, "startedAt": now(),
                "selectedShot": shots[0][0], "captureIsolation": "one selected shot per fresh emulator",
                "crossRouteStabilityVerified": False, "hostAtStart": host_before,
                "externalLiveIdentityVerification": external_release_acceptance(),
                "screenshots": [], "visualApproval": "pending", "publication": "not_performed"}
    save("capture-evidence.json", evidence)
    active_profile = None
    for shot_index, (name, kind, language, path, profile) in enumerate(shots):
        print(f"Opening {name}: {ORIGIN + path}", flush=True)
        record = {"name": name, "kind": kind, "language": language, "url": ORIGIN + path,
                  "status": "pending", "profile": profile, "imagesVisuallyReviewed": False,
                  "scrollActions": [], "sampleFailures": []}
        last_png, last_xml = None, None
        emulator_unavailable = False
        crash_log = None
        try:
            if active_profile != profile:
                density = DISPLAY_PROFILES[profile]["densityDpi"]
                adb("shell", "wm", "density", str(density))
                density_readback = adb("shell", "wm", "density")
                size_readback = adb("shell", "wm", "size")
                densities = re.findall(r"(?:Physical|Override) density:\s*(\d+)", density_readback)
                sizes = re.findall(r"(?:Physical|Override) size:\s*(\d+)x(\d+)", size_readback)
                require(densities and int(densities[-1]) == density and sizes
                        and tuple(map(int, sizes[-1])) == (WIDTH, HEIGHT), "Emulator display profile readback mismatch")
                environment["displayProfiles"][profile] = {
                    **DISPLAY_PROFILES[profile], "physicalPixels": [WIDTH, HEIGHT],
                    "nominalDisplayDp": [WIDTH * 160 / density, HEIGHT * 160 / density],
                    "wmDensityReadback": density_readback, "wmSizeReadback": size_readback,
                }
                active_profile = profile
            record["display"] = environment["displayProfiles"][profile]
            # The qualified manifest is singleTop and onNewIntent safely loads a trusted
            # URL in its existing WebView. Force-stop only the initial fresh launch.
            launch_flags = ["-S"] if shot_index == 0 else []
            record["launchStrategy"] = "initial_force_stop" if shot_index == 0 else "requested_singleTop_reuse"
            crash_log = BoundedCrashLog(serial, OUT / (name + ".startup-crash-log.txt"))
            record["startupCrashBufferDiagnostic"] = crash_log.report
            record["launchOutput"] = adb("shell", "am", "start", "-W", *launch_flags, "-n", PACKAGE + "/.MainActivity",
                "-a", "android.intent.action.VIEW", "-d", ORIGIN + path, timeout=35)[-2000:]
            started, previous, stable_frames, last_reason = time.monotonic(), None, 0, "waiting for content"
            ready, proof, masks, comparison_digest, stability_verified = False, {}, [], None, False
            last_ready_sample = None
            # Preserve real pixels even if accessibility setup cannot complete.
            last_png = capture_png_file(adb, name, record)
            require(png_dimensions(last_png) == (WIDTH, HEIGHT), "Raw screenshot is not 1080x1920")
            (OUT / (name + ".opening.png")).write_bytes(last_png)
            record["diagnosticOpeningPng"] = name + ".opening.png"
            time.sleep(12)  # Let the cold WebView settle before its first accessibility query.
            dump_attempt = 0
            while time.monotonic() - started < 75:
                remaining = 75 - (time.monotonic() - started)
                if remaining < 20:
                    record["accessibilityBudgetRemainingSeconds"] = round(remaining, 2)
                    break  # Do not start a query with less than connect+idle+dump allowance.
                # Keep a failure PNG before the potentially blocking UIAutomator call;
                # refresh it after XML below so an accepted frame still follows its proof.
                last_png = capture_png_file(adb, name, record)
                require(png_dimensions(last_png) == (WIDTH, HEIGHT), "Raw screenshot is not 1080x1920")
                remaining = 75 - (time.monotonic() - started)
                if remaining < 20:
                    record["accessibilityBudgetRemainingSeconds"] = round(remaining, 2)
                    last_xml, ready, comparison_digest = None, False, None
                    break  # This new diagnostic PNG has no matching XML proof.
                dump_attempt += 1
                dump_path = f"/sdcard/bsm-store-capture-{name}-{dump_attempt:02d}.xml"
                last_xml = None
                dump_budget = min(30, 75 - (time.monotonic() - started))
                dump_output = ""
                try:
                    dump_output = adb("shell", "uiautomator", "dump", dump_path, timeout=dump_budget)
                    # exec-out may return cat's missing-file message with host exit0.
                    # Parse only a fresh path; an idle/missing sample can retry in budget.
                    last_xml = adb("exec-out", "cat", dump_path, binary=True)
                    nodes = nodes_from(last_xml)
                except (subprocess.TimeoutExpired, subprocess.CalledProcessError, ET.ParseError) as sample_error:
                    prefix = name + "-sample-" + str(dump_attempt).zfill(2)
                    (OUT / (prefix + ".diagnostic.png")).write_bytes(last_png)
                    failure = {"attempt": dump_attempt, "at": now(), "elapsedSeconds": round(time.monotonic() - started, 2),
                               "reason": str(sample_error), "dumpPath": dump_path, "dumpOutput": dump_output[-2000:],
                               "diagnosticPng": prefix + ".diagnostic.png", "diagnosticPngSha256": sha(last_png)}
                    if last_xml:
                        (OUT / (prefix + ".xml-output.txt")).write_bytes(last_xml[:4000])
                        failure["xmlOutputDiagnostic"] = prefix + ".xml-output.txt"
                    for key in ("stdout", "stderr"):
                        value = getattr(sample_error, key, None)
                        if value:
                            failure["command" + key.title()] = (value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value))[-2000:]
                    record["sampleFailures"].append(failure)
                    last_xml, ready, proof, stable_frames, previous, comparison_digest = None, False, {}, 0, None, None
                    last_reason = "fresh accessibility sample unavailable: " + str(sample_error)
                    require(adb("get-state", timeout=5) == "device", "emulator unavailable after accessibility sample failure")
                    print(f"  {name}: accessibility sample {dump_attempt} unavailable; retry only within route budget", flush=True)
                    remaining = 75 - (time.monotonic() - started)
                    if remaining > 0:
                        time.sleep(min(2, remaining))
                    continue
                views = [node for node in nodes if node["package"] == PACKAGE and visible(node)
                         and node["class"] == "android.webkit.WebView"]
                if views:
                    x0, y0, x1, y1 = views[0]["bounds"]
                    record["appViewportPixels"] = [x0, y0, x1, y1]
                    record["appViewportDp"] = [(x1 - x0) * 160 / density, (y1 - y0) * 160 / density]
                ready, last_reason, proof = readiness(nodes, kind, language, project_path)
                last_png = capture_png_file(adb, name, record)
                require(png_dimensions(last_png) == (WIDTH, HEIGHT), "Raw screenshot is not 1080x1920")
                if kind == "browse" and not ready and proof.get("bottomControls") and time.monotonic() - started >= 12:
                    gesture = browse_scroll_gesture(nodes, len(record["scrollActions"]))
                    if gesture:
                        prefix = name + "-before-scroll-" + str(len(record["scrollActions"]) + 1).zfill(2)
                        (OUT / (prefix + ".png")).write_bytes(last_png)
                        (OUT / (prefix + ".xml")).write_bytes(last_xml)
                        gesture.update({"at": now(), "beforePng": prefix + ".png", "beforeXml": prefix + ".xml",
                                        "beforePngSha256": sha(last_png)})
                        adb("shell", "input", "swipe", *(str(value) for value in gesture["coordinates"]))
                        record["scrollActions"].append(gesture)
                        stable_frames, previous, comparison_digest, ready = 0, None, None, False
                        print(f"  {name}: real swipe {len(record['scrollActions'])}/8: {gesture['reason']}", flush=True)
                        time.sleep(2)
                        continue
                if ready and time.monotonic() - started >= 12:
                    comparison_digest, masks = comparison_signature(last_png, nodes)
                    stable_frames = stable_frames + 1 if previous == comparison_digest else 1
                    previous = comparison_digest
                    # Retain this complete XML/PNG pair separately from later diagnostics.
                    last_ready_sample = {"png": last_png, "xml": last_xml, "proof": proof,
                        "digest": comparison_digest, "masks": masks, "stableFrames": stable_frames,
                        "capturedAt": now()}
                    if stable_frames >= 2:
                        stability_verified = True
                        break
                else:
                    stable_frames, previous = 0, None
                print(f"  {name}: {last_reason}; elapsed={int(time.monotonic() - started)}s", flush=True)
                time.sleep(2)
            if not stability_verified:
                require(last_ready_sample is not None,
                        "Timed out waiting for verified visible route and controls: " + last_reason)
                # Recover only the complete ready pair, never a newer unproven diagnostic.
                last_png, last_xml = last_ready_sample["png"], last_ready_sample["xml"]
                proof, comparison_digest = last_ready_sample["proof"], last_ready_sample["digest"]
                masks, stable_frames = last_ready_sample["masks"], last_ready_sample["stableFrames"]
            (OUT / (name + ".png")).write_bytes(last_png)
            (OUT / (name + ".xml")).write_bytes(last_xml)
            record.update({"status": "captured_draft", "capturedAt": last_ready_sample["capturedAt"], "png": name + ".png",
                           "accessibility": name + ".xml", "bytes": len(last_png), "sha256": sha(last_png),
                           "width": WIDTH, "height": HEIGHT, "stableFrames": stable_frames,
                           "stabilityVerified": stability_verified,
                           "stabilityFallback": None if stability_verified else "75-second budget: retained complete UI-ready PNG/XML pair; pixel stability unverified",
                           "comparison": {"method": "exact decoded RGB/RGBA pixels outside identified logo/clock bounds",
                                          "sha256": comparison_digest, "excludedRegions": masks,
                                          "rawPngChanged": False},
                           "fiveNativeTabsVisible": len(proof["bottomControls"]) == 5,
                           "bottomControlEvidence": proof["bottomControls"], "routeLandmarks": proof["routeLandmarks"],
                           "imageAcceptance": "root visual review required"})
        except Exception as error:
            record.update({"status": "failed", "error": str(error)})
            if isinstance(error, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
                record["commandReturnCode"] = getattr(error, "returncode", None)
                for key in ("stdout", "stderr"):
                    value = getattr(error, key, None)
                    if value:
                        record["command" + key.title()] = (value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value))[-2000:]
            if last_png:
                (OUT / (name + ".failed.png")).write_bytes(last_png)
            if last_xml:
                (OUT / (name + ".failed.xml")).write_bytes(last_xml)
            try:
                record["emulatorStateAtFailure"] = adb("get-state", timeout=5)
            except Exception as state_error:
                record["emulatorStateAtFailure"] = "unavailable"
                record["emulatorStateError"] = str(state_error)
            emulator_unavailable = record["emulatorStateAtFailure"] != "device"
            record["hostAtFailure"] = host_memory_process_snapshot(host_before)
            if emulator_unavailable:
                record["emulatorExitKernelDiagnostic"] = emulator_exit_kernel_diagnostic(diagnostic_since)
            print(f"FAILED {name}: {error}", flush=True)
        finally:
            if crash_log:
                crash_log.stop()
        evidence["screenshots"].append(record)
        save("capture-evidence.json", evidence)
        if emulator_unavailable:
            evidence["unattemptedScreenshots"] = [shot[0] for shot in shots[shot_index + 1:]]
            evidence["captureStoppedReason"] = "emulator unavailable; remaining routes not attempted"
            save("capture-evidence.json", evidence)
            break
    evidence.update({"finishedAt": now(), "hostAtFinish": host_memory_process_snapshot(host_before),
                     "allRequestedFramesCaptured": len(evidence["screenshots"]) == len(shots)
                         and all(shot["status"] == "captured_draft" for shot in evidence["screenshots"]),
                     "allFramesStabilityVerified": all(shot.get("stabilityVerified") is True for shot in evidence["screenshots"])})
    save("capture-evidence.json", evidence)
    require(evidence["allRequestedFramesCaptured"], "Some native captures failed; review the preserved evidence")
    print("Raw native screenshot drafts captured. External before/after live identity acceptance and visual approval remain PENDING; no Play upload occurred.", flush=True)


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2 and sys.argv[1] in ("prepare", "capture"), "Use prepare or capture")
        prepare() if sys.argv[1] == "prepare" else capture()
    except Exception as error:
        save("capture-error.json", {"at": now(), "phase": sys.argv[1] if len(sys.argv) > 1 else "",
                                    "error": str(error), "publication": "not_performed"})
        print(f"Capture stopped: {error}", file=sys.stderr, flush=True)
        sys.exit(1)
