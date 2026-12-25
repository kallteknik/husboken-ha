"""Write verified originals only through a pinned network mount."""
import ctypes
import errno
import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .client import ExchangeError

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_VIDEO_BYTES = 24 * 1024 * 1024
MAX_TRANSFER_FILE_BYTES = 24 * 1024 * 1024
NETWORK_FILESYSTEMS = {"cifs", "smb3", "nfs", "nfs4"}


class OriginalFileError(ExchangeError):
    """Known transfer failure safe to report to Husboken."""

    def __init__(self, message, reason, status=None):
        super().__init__(message, status)
        self.transfer_reason = reason


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def valid_transfer_filename(name):
    if (not isinstance(name, str) or not name or name.startswith((".", " "))
            or name.endswith((".", " "))
            or re.search(r'[\\/<>:"|?*\x00-\x1f\x7f-\x9f]', name)
            or re.match(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]) *(?:\.|$)", name, re.IGNORECASE)):
        return False
    try:
        return len(name.encode("utf-8")) <= 240
    except UnicodeEncodeError:
        return False


def manifest(item):
    if not isinstance(item, dict):
        raise OriginalFileError("Invalid or unavailable original in Husboken", "source_unavailable")
    item_id = str(item.get("id", ""))
    name = item.get("name")
    is_video = item_id.startswith("v")
    is_file = item_id.startswith("f")
    extensions = r"(?:mp4|mov|webm)" if is_video else r"(?:jpg|png|gif|webp|avif)"
    if is_file:
        valid_name = valid_transfer_filename(name)
        minimum, maximum = 0, MAX_TRANSFER_FILE_BYTES
    else:
        valid_name = isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_]{1,75}\." + extensions, name)
        minimum, maximum = 1, MAX_VIDEO_BYTES if is_video else MAX_IMAGE_BYTES

    if (
        not re.fullmatch(r"[vf]?[1-9][0-9]{0,19}", item_id)
        or not valid_name
        or type(item.get("bytes")) is not int
        or not minimum <= item["bytes"] <= maximum
        or not re.fullmatch(r"[a-f0-9]{64}", str(item.get("sha256", "")))
    ):
        raise OriginalFileError("Invalid or unavailable original in Husboken", "source_unavailable")
    return item

def mount_id(fd):
    with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as info:
        return next(line.split()[1] for line in info if line.startswith("mnt_id:"))


def require_network(fd):
    try:
        current = mount_id(fd)
        with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
            for line in mounts:
                entry, details = line.split(" - ", 1)
                if entry.split()[0] == current and details.split()[0] in NETWORK_FILESYSTEMS:
                    return current
    except (OSError, StopIteration, ValueError):
        pass
    raise OriginalFileError("Destination is not on an available network share", "destination")


def identity(fd):
    entry = os.fstat(fd)
    return (require_network(fd), entry.st_dev, entry.st_ino)


@contextmanager
def destination(path, *, parent=None, create=False):
    # Pin the directory so a detached mount cannot redirect writes to local storage.
    if create:
        try:
            os.mkdir(path, dir_fd=parent)
        except FileExistsError:
            pass
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        mounted = require_network(fd)
        if parent is not None and mounted != require_network(parent):
            raise OriginalFileError("The destination folder is on a different mount", "destination")
        if os.fstatvfs(fd).f_flag & os.ST_RDONLY or not os.access(".", os.W_OK, dir_fd=fd):
            raise OriginalFileError("The destination folder is not writable", "destination")
        yield fd
    finally:
        os.close(fd)


def transfer_subfolder(item):
    return "download_devices" if item["id"].startswith("f") else "download_husboken"


@contextmanager
def transfer_destination(path, subfolder, *, create=False):
    with destination(path) as root:
        with destination(subfolder, parent=root, create=create) as folder:
            yield folder


def confirm_mount(path, subfolder, fd):
    with transfer_destination(path, subfolder) as current:
        if identity(fd) != identity(current):
            raise OriginalFileError("The destination network share changed", "destination")


def matching_file(fd, item):
    try:
        file = os.open(item["name"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return False
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise OriginalFileError(f"Filename conflict: {item['name']}", "conflict") from None
        raise
    with os.fdopen(file, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_size != item["bytes"]
                or hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]):
            raise OriginalFileError(f"Filename conflict: {item['name']}", "conflict")
    return True


def publish_noreplace(fd, temporary, name):
    """Atomically publish a complete file and preserve any competing file."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, "renameat2", None)
    if rename is not None:
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        if rename(fd, os.fsencode(temporary), fd, os.fsencode(name), 1) == 0:
            return
        failure = ctypes.get_errno()
        if failure not in {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP}:
            raise OSError(failure, os.strerror(failure))
    # Some mounts support hard links but lack RENAME_NOREPLACE.
    os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)


def download(url, token, item, output):
    request = Request(url, data=json.dumps({
        "operation": "original_download_v1", "id": item["id"], "sha256": item["sha256"],
    }).encode(), headers={"X-Husboken-Token": f"Bearer {token}", "Content-Type": "application/json"})
    digest = hashlib.sha256()
    received = 0
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            if response.status != 200 or response.headers.get_content_type() != "application/octet-stream":
                raise OriginalFileError("Unexpected original download response", "network")
            while chunk := response.read(64 * 1024):
                received += len(chunk)
                if received > item["bytes"]:
                    raise OriginalFileError("Original size differs from Husboken", "integrity")
                digest.update(chunk)
                output.write(chunk)
    except HTTPError as error:
        reason = {404: "source_unavailable", 409: "integrity"}.get(error.code, "network")
        raise OriginalFileError(f"Original download failed: HTTP {error.code}", reason, error.code) from None
    except (URLError, TimeoutError):
        raise OriginalFileError("Original download failed", "network") from None
    if received != item["bytes"] or digest.hexdigest() != item["sha256"]:
        raise OriginalFileError("Original size or SHA-256 differs from Husboken", "integrity")


def save_original(path, entry_id, url, token, item):
    temporary = f".husboken-{hashlib.sha256(entry_id.encode()).hexdigest()[:16]}-{item['id']}.part"
    subfolder = transfer_subfolder(item)
    with transfer_destination(path, subfolder, create=True) as folder:
        def clear_temporary():
            try:
                os.unlink(temporary, dir_fd=folder)
            except FileNotFoundError:
                pass

        clear_temporary()
        if matching_file(folder, item):
            confirm_mount(path, subfolder, folder)
            return
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as stream:
                download(url, token, item, stream)
                stream.flush()
                os.fsync(stream.fileno())
            confirm_mount(path, subfolder, folder)
            try:
                publish_noreplace(folder, temporary, item["name"])
            except FileExistsError:
                if not matching_file(folder, item):
                    raise OriginalFileError(f"Filename conflict: {item['name']}", "conflict") from None
        finally:
            clear_temporary()


def verify_original(path, item):
    subfolder = transfer_subfolder(item)
    with transfer_destination(path, subfolder) as folder:
        if not matching_file(folder, item):
            raise OriginalFileError(f"Original is missing on the network share: {item['name']}", "destination")
        confirm_mount(path, subfolder, folder)


def valid_destination(path):
    parsed = Path(path)
    return parsed.is_absolute() and ".." not in parsed.parts and parsed != Path("/")
