"""Per-user search keys in Windows Credential Manager, scoped to this machine."""
import ctypes
from ctypes import wintypes
import os

SERVICES = {
    "scholar": ("Semantic Scholar", "SEMANTIC_SCHOLAR_API_KEY"),
    "openalex": ("OpenAlex", "OPENALEX_API_KEY"),
}
GENERIC = 1
LOCAL_MACHINE = 2
NOT_FOUND = 1168
MAX_BYTES = 2560


class Credential(ctypes.Structure):
    """CREDENTIALW from wincred.h."""
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def target(service):
    return "chatgptsol/" + SERVICES[service][0]


def windows():
    if os.name != "nt":
        raise OSError("Windows Credential Manager is unavailable.")
    return ctypes.WinDLL("Advapi32", use_last_error=True)


def validate(value):
    if not isinstance(value, str):
        raise ValueError("Enter an API key.")
    value = value.strip()
    if len(value) > MAX_BYTES:
        raise ValueError("The key is too long for Windows Credential Manager.")
    if not value or any(not 33 <= ord(c) <= 126 for c in value):
        raise ValueError("Paste the API key without spaces or line breaks.")
    return value


def read(service):
    if os.name != "nt":
        return ""
    api = windows()
    record = ctypes.POINTER(Credential)()
    if not api.CredReadW(target(service), GENERIC, 0, ctypes.byref(record)):
        if ctypes.get_last_error() == NOT_FOUND:
            return ""
        raise OSError("Cannot read Windows Credential Manager.")
    try:
        entry = record.contents
        if not entry.CredentialBlob or not 0 < entry.CredentialBlobSize <= MAX_BYTES:
            raise OSError("Invalid saved credential.")
        return validate(ctypes.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode("ascii"))
    except ValueError:
        raise OSError("Invalid saved credential.") from None
    finally:
        api.CredFree(record)


def save(service, value):
    data = validate(value).encode("ascii")
    blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    entry = Credential(Type=GENERIC, TargetName=target(service), Persist=LOCAL_MACHINE,
                       CredentialBlobSize=len(data), CredentialBlob=blob, UserName="chatgptsol")
    if not windows().CredWriteW(ctypes.byref(entry), 0):
        raise OSError("Cannot save the key in Windows Credential Manager.")


def forget(service):
    if not windows().CredDeleteW(target(service), GENERIC, 0) and ctypes.get_last_error() != NOT_FOUND:
        raise OSError("Cannot remove the key from Windows Credential Manager.")


def resolve(service, typed=""):
    """A one-run override wins, followed by the environment and the saved key."""
    value = typed.strip() or os.getenv(SERVICES[service][1], "").strip()
    if value:
        return validate(value)
    try:
        return read(service)
    except OSError:
        raise RuntimeError(f"{SERVICES[service][0]} key unavailable. Enter a key for this search "
                           "or check Windows Credential Manager.") from None


def status(service):
    """Expose presence and precedence only, never the secret."""
    try:
        saved = bool(read(service))
    except OSError:
        saved = None
    return {"saved": saved, "environment": bool(os.getenv(SERVICES[service][1], "").strip())}
