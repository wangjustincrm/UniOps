"""What a person may attach, known from the bytes and never from the name (docs/design/record-files.md §6.2, §12.1).

`detect(data, name)` answers the file's type from a fixed table, or refuses with the words a person reads. The
bytes' first signature decides. An Office file is a ZIP (2007+) or an OLE2 file (older): only its directory is read
(the ZIP's central directory, the OLE2 directory sectors), with caps, and nothing is ever inflated or extracted. The
name must agree with the type found. Text is UTF-8 (or UTF-16 with its mark), without NUL, and never markup a browser
runs (HTML, SVG, XHTML). Everything else is refused: programs, scripts, other archives, anything not in the table.
`clean_name` is the name as it is kept (§6.4)."""
from __future__ import annotations

import re
import struct
import unicodedata
from dataclasses import dataclass

MAX_ENTRIES = 2_000                       # a ZIP's or an OLE2 file's directory entries
MAX_DECLARED = 200 * 1024 * 1024          # a ZIP's declared uncompressed bytes, in total
MAX_RATIO = 100                           # declared uncompressed / compressed, in total and per large entry
RATIO_FROM = 1024 * 1024                  # an entry's own ratio counts from this size (a tiny XML part compresses well)
NAME_MAX = 200


@dataclass(frozen=True)
class FileType:
    key: str
    label: str            # "PDF", "PNG picture": in the refusals' words
    media_type: str       # stored; the viewer chooses from it
    extensions: tuple[str, ...]
    family: str           # the allowed list, in words: "PDF", "pictures", "Office files without macros", …


TYPES: dict[str, FileType] = {t.key: t for t in (
    FileType("pdf", "PDF", "application/pdf", ("pdf",), "PDF"),
    FileType("png", "PNG picture", "image/png", ("png",), "pictures"),
    FileType("jpeg", "JPEG picture", "image/jpeg", ("jpg", "jpeg"), "pictures"),
    FileType("gif", "GIF picture", "image/gif", ("gif",), "pictures"),
    FileType("webp", "WebP picture", "image/webp", ("webp",), "pictures"),
    FileType("tiff", "TIFF picture", "image/tiff", ("tif", "tiff"), "pictures"),
    FileType("heic", "HEIC picture", "image/heic", ("heic", "heif"), "pictures"),
    FileType("docx", "Word document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             ("docx",), "Office files without macros"),
    FileType("xlsx", "Excel workbook", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             ("xlsx",), "Office files without macros"),
    FileType("pptx", "PowerPoint presentation",
             "application/vnd.openxmlformats-officedocument.presentationml.presentation", ("pptx",),
             "Office files without macros"),
    FileType("doc", "Word document (old format)", "application/msword", ("doc",), "Office files without macros"),
    FileType("xls", "Excel workbook (old format)", "application/vnd.ms-excel", ("xls",), "Office files without macros"),
    FileType("ppt", "PowerPoint presentation (old format)", "application/vnd.ms-powerpoint", ("ppt",),
             "Office files without macros"),
    FileType("msg", "Outlook message", "application/vnd.ms-outlook", ("msg",), "mail"),
    FileType("eml", "e-mail", "message/rfc822", ("eml",), "mail"),
    FileType("text", "text", "text/plain", ("txt", "edi"), "text"),
    FileType("csv", "CSV", "text/csv", ("csv",), "CSV"),
    FileType("json", "JSON", "application/json", ("json",), "text"),
    FileType("xml", "XML", "application/xml", ("xml",), "text"),
)}
TEXT_KEYS = ("text", "csv", "json", "xml", "eml")
DEFAULT_TYPES = tuple(TYPES)


class Refused(Exception):
    """A file that cannot be attached: `code` (record_file.type, .markup, .macros, .mismatch, .empty) and the words."""

    def __init__(self, code: str, words: str, found: str | None = None) -> None:
        super().__init__(words)
        self.code, self.words, self.found = code, words, found

    @property
    def logged(self) -> bool:
        """A program, a web page or macros: someone tried to place one (§6.5, Q7)."""
        return self.code in ("record_file.markup", "record_file.macros") or self.found == "program"


def a(label: str) -> str:
    """"a PDF", "an Excel workbook"."""
    return f"{'an' if label[:1].lower() in 'aeiou' else 'a'} {label}"


def allowed_words(types: tuple[str, ...] = DEFAULT_TYPES) -> str:
    return ", ".join(dict.fromkeys(TYPES[k].family for k in types))


def extensions_of(types: tuple[str, ...] = DEFAULT_TYPES) -> list[str]:
    return [e for k in types for e in TYPES[k].extensions]


# ── names ────────────────────────────────────────────────────────────────────
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
# zero-width, direction marks, embeddings and overrides, isolates, the byte-order mark: a name never hides its end
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")


def extension(name: str) -> str:
    base = name.rsplit(".", 1)
    return base[1].lower() if len(base) == 2 and base[0] else ""


def clean_name(raw: str | None, fallback_ext: str = "") -> str:
    """The last path part, NFC, without controls or invisible marks, without leading or trailing dots and spaces, at
    most 200 characters keeping the extension; empty: "file" with the type's extension."""
    name = re.split(r"[\\/]", raw or "")[-1]
    name = unicodedata.normalize("NFC", name)
    name = _INVISIBLE.sub("", _CONTROLS.sub("", name)).strip(" .")
    if not name or name.startswith("."):
        name = name.lstrip(".") or ("file" + (f".{fallback_ext}" if fallback_ext else ""))
    if len(name) > NAME_MAX:
        ext = extension(name)
        keep = NAME_MAX - (len(ext) + 1 if ext else 0)
        name = (name[:keep].rstrip(" .") + (f".{ext}" if ext else "")) if keep > 0 else name[:NAME_MAX]
    return name


# ── signatures ───────────────────────────────────────────────────────────────
_PROGRAMS = (b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
             b"\xca\xfe\xba\xbe", b"#!", b"\x00asm", b"dex\n")
_ARCHIVES = (b"Rar!", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00", b"MSCF", b"\x28\xb5\x2f\xfd")
_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HEIF_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"heif")
_MARKUP_ROOTS = ("html", "svg", "script", "xhtml", "iframe", "head", "body", "object", "embed")
_MARKUP_NS = (b"http://www.w3.org/1999/xhtml", b"http://www.w3.org/2000/svg")


def _signature(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS:
        return "heic"
    return None


def _bad(what: str, name: str) -> Refused:
    """The type refusal (§6.5): a program says so; anything else is "not a file that can be attached"."""
    if what == "a program":
        return Refused("record_file.type", f"{name} is a program: programs cannot be attached. "
                                           f"Allowed: {allowed_words()}.", found="program")
    return Refused("record_file.type", f"{name} is {what}: it is not a file that can be attached. "
                                       f"Allowed: {allowed_words()}.", found="other")


# ── ZIP: the central directory only ─────────────────────────────────────────
def _zip_names(data: bytes, name: str) -> list[str]:
    """The entries' names, from the central directory, with the caps checked; nothing is inflated."""
    start = max(0, len(data) - 65_557)
    i = data.rfind(b"PK\x05\x06", start)
    if i < 0 or i + 22 > len(data):
        raise _bad("a damaged ZIP file", name)
    _, _, _, _, total, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", data[i:i + 22])
    if total == 0xFFFF or cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        raise _bad("a ZIP file too large to check (ZIP64)", name)
    if total > MAX_ENTRIES:
        raise _bad(f"an archive of {total} parts (at most {MAX_ENTRIES} are checked)", name)
    if cd_off + cd_size > i:
        raise _bad("a damaged ZIP file", name)
    names: list[str] = []
    declared = packed = 0
    swollen = False
    p = cd_off
    for _ in range(total):
        if data[p:p + 4] != b"PK\x01\x02" or p + 46 > i:
            raise _bad("a damaged ZIP file", name)
        (_, _, _, _, _, _, _, _, csize, usize, nlen, elen, clen, _, _, _, _) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", data[p:p + 46])
        if csize == 0xFFFFFFFF or usize == 0xFFFFFFFF:
            raise _bad("a ZIP file too large to check (ZIP64)", name)
        names.append(data[p + 46:p + 46 + nlen].decode("utf-8", "replace"))
        declared += usize
        packed += csize
        swollen = swollen or (usize >= RATIO_FROM and usize > MAX_RATIO * max(csize, 1))
        p += 46 + nlen + elen + clen
    if declared > MAX_DECLARED:
        raise _bad(f"an archive that would unpack to {declared // (1024 * 1024)} MB", name)
    if swollen or (declared > MAX_RATIO * max(packed, 1) and declared >= RATIO_FROM):
        raise _bad("an archive that unpacks far larger than it is", name)
    return names


def _office_zip(data: bytes, name: str) -> str:
    names = _zip_names(data, name)
    low = {n.lower() for n in names}
    if any(n.endswith("vbaproject.bin") for n in low):
        raise Refused("record_file.macros", f"{name} holds macros: save it without macros (.docx, .xlsx or .pptx) "
                                            "and attach that.", found="macros")
    if "[content_types].xml" in low:
        for part, key in (("word/document.xml", "docx"), ("xl/workbook.xml", "xlsx"), ("ppt/presentation.xml", "pptx")):
            if part in low:
                return key
    raise _bad("an archive (ZIP)", name)


# ── OLE2: the directory sectors only ────────────────────────────────────────
def _ole_names(data: bytes, name: str) -> list[str]:
    if len(data) < 512:
        raise _bad("a damaged Office file", name)
    shift = struct.unpack("<H", data[0x1E:0x20])[0]
    if shift not in (9, 12):
        raise _bad("a damaged Office file", name)
    size = 1 << shift
    n_fat, first_dir = struct.unpack("<I", data[0x2C:0x30])[0], struct.unpack("<I", data[0x30:0x34])[0]
    difat = list(struct.unpack("<109I", data[0x4C:0x4C + 436]))[:min(n_fat, 109)]
    if n_fat > 109:  # a FAT larger than the header's own list: far past any office file under the size cap
        raise _bad("an Office file too large to check", name)

    def sector(n: int) -> bytes:
        off = (n + 1) * size
        if n >= 0xFFFFFFFA or off + size > len(data):
            raise _bad("a damaged Office file", name)
        return data[off:off + size]

    fat: list[int] = []
    for s in difat:
        fat.extend(struct.unpack(f"<{size // 4}I", sector(s)))
    names: list[str] = []
    seen: set[int] = set()
    s = first_dir
    while s < 0xFFFFFFFA:
        if s in seen or s >= len(fat):
            raise _bad("a damaged Office file", name)
        seen.add(s)
        block = sector(s)
        for k in range(0, size, 128):
            e = block[k:k + 128]
            n = struct.unpack("<H", e[64:66])[0]
            if 2 <= n <= 64 and e[66] in (1, 2):  # a storage or a stream
                names.append(e[:n - 2].decode("utf-16-le", "replace"))
            if len(names) > MAX_ENTRIES:
                raise _bad(f"an Office file of more than {MAX_ENTRIES} parts", name)
        s = fat[s]
    return names


def _office_ole(data: bytes, name: str) -> str:
    names = _ole_names(data, name)
    if any(n in ("Macros", "_VBA_PROJECT_CUR", "_VBA_PROJECT", "VBA") for n in names):
        raise Refused("record_file.macros", f"{name} holds macros: save it without macros and attach that.",
                      found="macros")
    if "WordDocument" in names:
        return "doc"
    if "Workbook" in names or "Book" in names:
        return "xls"
    if "PowerPoint Document" in names:
        return "ppt"
    if any(n.startswith("__substg1.0_") or n == "__properties_version1.0" for n in names):
        return "msg"
    raise _bad("an Office file of a kind that is not allowed", name)


# ── text ─────────────────────────────────────────────────────────────────────
def _text(data: bytes) -> str | None:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    elif data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            t = data.decode("utf-16")
        except UnicodeDecodeError:
            return None
        return None if "\x00" in t else t
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


_ROOT = re.compile(r"<\s*([A-Za-z][\w:.-]*)")


def _markup(text: str) -> bool:
    """HTML, SVG or XHTML: what a browser would run, whatever the name says."""
    head = text[:8192].lstrip().lower()
    if head.startswith("<!doctype html"):
        return True
    m = _ROOT.search(re.sub(r"<\?.*?\?>|<!--.*?-->|<!doctype[^>]*>", "", head, flags=re.S))
    if m and m.group(1).split(":")[-1] in _MARKUP_ROOTS and head.lstrip().startswith(("<", "\ufeff<")):
        return True
    raw = text[:8192].encode("utf-8", "replace")
    return any(ns in raw for ns in _MARKUP_NS)


def _eml(text: str) -> bool:
    first = text[:2048].splitlines()[:8]
    return sum(1 for ln in first if re.match(r"^(From|To|Subject|Date|Received|Message-ID|MIME-Version|Return-Path):",
                                             ln, re.I)) >= 2


# ── the answer ───────────────────────────────────────────────────────────────
def detect(data: bytes, name: str, types: tuple[str, ...] = DEFAULT_TYPES) -> FileType:
    """The file's type from its bytes, agreeing with its name; or Refused with the words."""
    shown = name or "The file"
    if not data:
        raise Refused("record_file.empty", f"{shown} is empty.")
    if data.startswith(_PROGRAMS):
        raise _bad("a program", shown)
    if data.startswith(_ARCHIVES) or data[257:262] == b"ustar":
        raise _bad("an archive", shown)
    key = _signature(data)
    if key is None and data.startswith(b"PK\x03\x04"):
        key = _office_zip(data, shown)
    elif key is None and data.startswith(b"PK"):
        raise _bad("an archive (ZIP)", shown)
    elif key is None and data.startswith(_OLE2):
        key = _office_ole(data, shown)
    elif key is None:
        text = _text(data)
        if text is None:
            raise _bad("not a kind of file that can be attached", shown)
        if _markup(text):
            raise Refused("record_file.markup", f"{shown} holds a web page (HTML or SVG): web pages cannot be "
                                                "attached.", found="markup")
        ext = extension(name)
        key = "text" if not ext else next((k for k in TEXT_KEYS if ext in TYPES[k].extensions), None)
        if key == "eml" and not _eml(text):
            key = None
        if key is None:
            want = next((t for t in TYPES.values() if ext in t.extensions), None)
            raise Refused("record_file.mismatch", f"{shown} is text, not "
                          f"{a(want.label) if want else 'a .' + ext + ' file'}: rename it .txt.", found="text")
    t = TYPES[key]
    if key not in types:
        raise Refused("record_file.type", f"{shown} is {a(t.label)}: this record takes only "
                                          f"{allowed_words(types)}.", found=t.key)
    ext = extension(name)
    if ext and ext not in t.extensions:
        want = next((x for x in TYPES.values() if ext in x.extensions), None)
        raise Refused("record_file.mismatch",
                      f"{shown} is {a(t.label)}, not {a(want.label) if want else 'a .' + ext + ' file'}: "
                      f"rename it .{t.extensions[0]}.", found=t.key)
    return t


__all__ = ["DEFAULT_TYPES", "MAX_DECLARED", "MAX_ENTRIES", "MAX_RATIO", "TYPES", "FileType", "Refused",
           "a", "allowed_words", "clean_name", "detect", "extension", "extensions_of"]
