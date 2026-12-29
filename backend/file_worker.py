"""Single-use reader for files a person attached. Runs as its own process with fixed memory and time.

It parses untrusted bytes and returns plain text. It opens no other file, follows no link, runs no macro or formula, and
unpacks nothing to disk. Usage: file_worker.py KIND PACKAGES [render DIRECTORY page,page] with the file on stdin."""
import csv
from datetime import datetime, timedelta
from io import BytesIO, StringIO
import json
import os
import re
import sys
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib

MAX_TEXT = 3_000_000        # characters kept from one file
MAX_PART = 80_000_000       # one unpacked part of an Office file
MAX_ROWS, MAX_CELLS = 100_000, 600_000


class Unreadable(Exception):
    pass


def restrict():
    """512 MB would be tight for a large PDF, so this allows 1.5 GB, one minute of processor time and no child processes."""
    if os.name != "nt":
        return
    import ctypes
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = api.GetCurrentProcess.restype = ctypes.c_void_p
    job = ctypes.c_void_p(api.CreateJobObjectW(None, None))
    limits = ctypes.create_string_buffer(144)
    ctypes.c_int64.from_buffer(limits, 0).value = 60 * 10_000_000
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2 | 0x8 | 0x100
    ctypes.c_uint32.from_buffer(limits, 40).value = 1
    ctypes.c_uint64.from_buffer(limits, 112).value = 1536 << 20
    if not job or not api.SetInformationJobObject(job, 9, limits, 144) or not api.AssignProcessToJobObject(job, ctypes.c_void_p(api.GetCurrentProcess())):
        raise RuntimeError("Resource limits are unavailable")


class Writer:
    """Collects text with named places (a page, a sheet, a heading) that a reader can cite."""

    def __init__(self):
        self.parts, self.size, self.places, self.cut = [], 0, [], False

    def place(self, label):
        self.places.append([" ".join(label.split())[:120], self.size])

    def add(self, text):
        text = text.replace("\x00", "")
        if self.size + len(text) > MAX_TEXT:
            text, self.cut = text[:MAX_TEXT - self.size], True
        self.parts.append(text)
        self.size += len(text)

    def result(self, **extra):
        return dict(text="".join(self.parts), places=self.places[:5000], cut=self.cut, **extra)


# Plain text ------------------------------------------------------------------------------------------------------

def decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:4096]:
        raise Unreadable("This looks like a binary file, not text.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def text_file(data, out, headings):
    text = decode(data).replace("\r\n", "\n")
    fenced = False
    for line in text.splitlines(keepends=True):
        if headings:
            if line.startswith(("```", "~~~")):
                fenced = not fenced
            elif not fenced and (match := re.match(r"#{1,4}\s+(.+)", line)):
                out.place(match[1])
        out.add(line)
        if out.cut:
            break
    return out.result()


def number(text):
    """A cell's value, as a number when it plainly is one. Codes such as 007 and long ids stay text."""
    raw = text.strip()
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?", raw):
        return float(raw) if "." in raw else int(raw)
    if re.fullmatch(r"-?[$€£]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?[$€£]\d+(?:\.\d+)?", raw):
        value = float(re.sub(r"[,$€£]", "", raw))
        return int(value) if value.is_integer() and "." not in raw else value
    return raw


def shown(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return " ".join(str(value).split())


def sheet(out, name, rows, sheets):
    """Write one table as text and keep its values for exact questions."""
    rows = [row for row in rows if any(cell not in (None, "") for cell in row)]
    if not rows:
        return
    width = max(map(len, rows))
    out.place(name)
    out.add(f"# {name} ({len(rows) - 1:,} rows, {width} columns)\n")
    for row in rows:
        out.add(" | ".join(map(shown, row)) + "\n")
        if out.cut:
            break
    out.add("\n")
    if len(rows) > 1:
        sheets.append(dict(name=name, columns=[shown(cell) for cell in rows[0]] + [""] * (width - len(rows[0])), rows=[list(row) for row in rows[1:]]))


def table_file(data, out):
    text = decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    csv.field_size_limit(200_000)
    rows, cells, cut = [], 0, False
    try:
        for row in csv.reader(StringIO(text), dialect):
            rows.append([number(cell) for cell in row])
            cells += len(row)
            if len(rows) > MAX_ROWS or cells > MAX_CELLS:
                cut = True
                break
    except csv.Error as error:
        raise Unreadable(f"The table could not be read ({error}).") from None
    sheets = []
    sheet(out, "Table", rows, sheets)
    out.cut |= cut
    return out.result(sheets=sheets)


# Office files ----------------------------------------------------------------------------------------------------

class Office:
    def __init__(self, data):
        try:
            self.zip = ZipFile(BytesIO(data))
        except BadZipFile:
            raise Unreadable("The file is damaged, password protected, or saved in an older format.") from None
        parts = self.zip.infolist()
        if len(parts) > 4000 or sum(part.file_size for part in parts) > 400_000_000:
            raise Unreadable("The file unpacks to an unreasonable size.")
        self.parts = {part.filename: part for part in parts}

    def xml(self, name, start=None, end=None, text=None):
        part = self.parts.get(name)
        if part is None:
            return False
        if part.file_size > MAX_PART or part.flag_bits & 1 or part.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise Unreadable("Part of the file is too large or encrypted.")

        def refuse(*_):
            raise Unreadable("The file contains an embedded definition that Core does not open.")
        parser = expat.ParserCreate(namespace_separator=" ")
        parser.buffer_text = True
        parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = parser.ExternalEntityRefHandler = refuse
        short = lambda tag: tag.rpartition(" ")[2]  # noqa: E731
        parser.StartElementHandler = (lambda tag, attrs: start(short(tag), {short(k): v for k, v in attrs.items()})) if start else None
        parser.EndElementHandler = (lambda tag: end(short(tag))) if end else None
        parser.CharacterDataHandler = text
        size = 0
        with self.zip.open(part) as source:
            while block := source.read(1 << 20):
                size += len(block)
                if size > MAX_PART:
                    raise Unreadable("Part of the file is too large.")
                parser.Parse(block)
        parser.Parse(b"", True)
        return True


def word_file(data, out):
    office = Office(data)
    state = dict(skip=0, text=False, style="", line=[], cells=None, cell=[], body=False)

    def start(tag, attrs):
        if state["skip"] or tag in ("del", "moveFrom", "instrText", "drawing", "object", "pict"):
            state["skip"] += 1
        elif tag == "body":
            state["body"] = True
        elif tag == "p":
            state["line"], state["style"] = [], ""
        elif tag == "pStyle":
            state["style"] = attrs.get("val", "")
        elif tag == "numPr":
            state["style"] = state["style"] or "list"
        elif tag == "t":
            state["text"] = True
        elif tag in ("tab", "br", "cr"):
            state["line"].append("\t" if tag == "tab" else "\n")
        elif tag == "tr":
            state["cells"] = []
        elif tag == "tc":
            state["cell"] = []

    def end(tag):
        if state["skip"]:
            state["skip"] -= 1
        elif tag == "t":
            state["text"] = False
        elif tag == "p":
            line = "".join(state["line"]).strip()
            if state["cells"] is not None:
                state["cell"].append(line)
            elif line:
                heading = re.fullmatch(r"(?:Heading|berschrift|Titre)(\d)|Title", state["style"])
                if heading:
                    out.place(line)
                    line = "#" * min(4, int(heading[1] or 1)) + " " + line
                elif state["style"] == "list" or "List" in state["style"]:
                    line = "- " + line
                out.add(line + "\n")
        elif tag == "tc" and state["cells"] is not None:
            state["cells"].append(" ".join(filter(None, state["cell"])))
        elif tag == "tr" and state["cells"] is not None:
            out.add(" | ".join(state["cells"]) + "\n")
            state["cells"] = None

    def text(value):
        if state["text"] and not state["skip"]:
            state["line"].append(value)
    if not office.xml("word/document.xml", start, end, text) or not state["body"]:
        raise Unreadable("This is not a Word document that Core can read. Save it as .docx.")
    return out.result()


DATES = frozenset((*range(14, 23), 45, 46, 47))


def excel_file(data, out):
    office = Office(data)
    strings, names, targets = [], [], {}
    current = []

    def text(value):
        if current is not None:
            current.append(value)

    reading = {"on": False}

    def s_start(tag, attrs):
        if tag == "si":
            current.clear()
        reading["on"] = tag == "t"

    def s_end(tag):
        if tag == "si":
            strings.append("".join(current))
        reading["on"] = False
    office.xml("xl/sharedStrings.xml", s_start, s_end, lambda value: current.append(value) if reading["on"] else None)
    formats, styles, inside = {}, [], {"cellXfs": False}
    base = {"date1904": False}

    def f_start(tag, attrs):
        if tag == "numFmt":
            formats[attrs.get("numFmtId")] = attrs.get("formatCode", "")
        elif tag == "cellXfs":
            inside["cellXfs"] = True
        elif tag == "xf" and inside["cellXfs"]:
            key = attrs.get("numFmtId", "0")
            code = re.sub(r"\"[^\"]*\"|\[[^\]]*\]|\\.", "", formats.get(key, ""))
            styles.append(int(key) in DATES or bool(re.search(r"[dyhs]", code, re.I) and not re.search(r"[#0?]", code)))
    office.xml("xl/styles.xml", f_start, lambda tag: inside.update(cellXfs=False) if tag == "cellXfs" else None)

    def b_start(tag, attrs):
        if tag == "sheet":
            names.append((attrs.get("name", "Sheet"), attrs.get("id"), attrs.get("state", "visible")))
        elif tag == "workbookPr":
            base["date1904"] = attrs.get("date1904") in ("1", "true")
    if not office.xml("xl/workbook.xml", b_start):
        raise Unreadable("This is not an Excel workbook that Core can read. Save it as .xlsx.")
    office.xml("xl/_rels/workbook.xml.rels", lambda tag, attrs: targets.update({attrs.get("Id"): attrs.get("Target", "")}))
    sheets, total, hidden = [], 0, 0
    for name, key, visible in names[:60]:
        target = targets.get(key, "").lstrip("/")
        path = target if target.startswith("xl/") else "xl/" + target
        rows, row, cell = [], [], {}
        value = []

        def c_start(tag, attrs):
            if tag == "row":
                row.clear()
            elif tag == "c":
                value.clear()
                letters = re.match(r"[A-Z]*", attrs.get("r", ""))[0]
                column = 0
                for letter in letters:
                    column = column * 26 + ord(letter) - 64
                cell.update(kind=attrs.get("t", "n"), style=int(attrs.get("s", 0) or 0), column=(column or len(row) + 1) - 1, take=False)
            elif tag in ("v", "t"):
                cell["take"] = True

        def c_end(tag):
            nonlocal total
            if tag in ("v", "t"):
                cell["take"] = False
            elif tag == "c":
                raw = "".join(value)
                if cell["column"] > 2000:
                    return
                while len(row) < cell["column"]:
                    row.append(None)
                row.append(convert(raw, cell["kind"], cell["style"]))
                total += 1
            elif tag == "row":
                rows.append(list(row))
                if len(rows) > MAX_ROWS or total > MAX_CELLS:
                    out.cut = True
                    raise StopIteration

        def convert(raw, kind, style):
            if raw == "":
                return None
            if kind == "s":
                return strings[int(raw)] if int(raw) < len(strings) else ""
            if kind == "b":
                return "TRUE" if raw == "1" else "FALSE"
            if kind in ("str", "inlineStr", "e", "d"):
                return raw
            amount = float(raw)
            if style < len(styles) and styles[style] and 0 <= amount < 2_958_466:
                moment = (datetime(1904, 1, 1) if base["date1904"] else datetime(1899, 12, 30)) + timedelta(seconds=round(amount * 86400))
                return moment.strftime("%H:%M:%S" if amount < 1 else "%Y-%m-%d" if amount == int(amount) else "%Y-%m-%d %H:%M")
            return int(amount) if amount.is_integer() and abs(amount) < 1e15 else amount
        try:
            office.xml(path, c_start, c_end, lambda data: value.append(data) if cell.get("take") else None)
        except StopIteration:
            pass
        hidden += visible != "visible"
        sheet(out, name if visible == "visible" else f"{name} (hidden sheet)", rows, sheets)
        if out.cut:
            break
    return out.result(sheets=sheets)


def slides_file(data, out):
    office = Office(data)
    order = sorted((name for name in office.parts if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)), key=lambda name: int(re.search(r"\d+", name)[0]))
    if not order:
        raise Unreadable("This is not a PowerPoint file that Core can read. Save it as .pptx.")
    for index, name in enumerate(order[:1000], 1):
        lines, line, take = [], [], {"on": False}
        office.xml(name, lambda tag, attrs: take.update(on=tag == "t"),
                   lambda tag: (take.update(on=False), (lines.append("".join(line)), line.clear()) if tag == "p" else None),
                   lambda value: line.append(value) if take["on"] else None)
        out.place(f"Slide {index}")
        out.add(f"[Slide {index}]\n" + "\n".join(text for text in lines if text.strip()) + "\n\n")
    return out.result(pages=len(order))


# PDF -------------------------------------------------------------------------------------------------------------

def open_pdf(data):
    import pypdfium2 as pdfium
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        raise Unreadable("This PDF needs a password. Save a copy without one." if "assword" in str(error) else "This PDF is damaged or not a PDF.") from None


def pdf_file(data, out):
    document = open_pdf(data)
    pages, scanned = len(document), []
    for index in range(min(pages, 3000)):
        page = document[index]
        words = page.get_textpage()
        text = words.get_text_bounded().replace("\r\n", "\n").replace("\ufffe", "").replace("\u00ad", "").strip()
        words.close()
        page.close()
        if len(re.sub(r"\W", "", text)) < 12:
            scanned.append(index + 1)
        out.place(f"Page {index + 1}")
        out.add(f"[Page {index + 1}]\n{text}\n\n")
        if out.cut:
            break
    return out.result(pages=pages, scanned=scanned)


def png(width, height, rows):
    def block(kind, body):
        return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")
    head = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes((8, 0, 0, 0, 0))
    return b"\x89PNG\r\n\x1a\n" + block(b"IHDR", head) + block(b"IDAT", zlib.compress(b"".join(b"\0" + row for row in rows), 1)) + block(b"IEND", b"")


def render(data, folder, wanted):
    """Greyscale pictures of scanned pages for text recognition."""
    document = open_pdf(data)
    done = []
    for index in wanted:
        page = document[index - 1]
        width, height = page.get_size()
        scale = min(200 / 72, 2500 / max(width, height, 1))
        bitmap = page.render(scale=scale, grayscale=True)
        buffer, stride = bytes(bitmap.buffer), bitmap.stride
        rows = [buffer[y * stride:y * stride + bitmap.width] for y in range(bitmap.height)]
        with open(os.path.join(folder, f"{index}.png"), "xb") as file:
            file.write(png(bitmap.width, bitmap.height, rows))
        done.append(index)
        bitmap.close()
        page.close()
    return dict(rendered=done)


def main():
    kind, packages, *rest = sys.argv[1:]
    if packages != "-":
        sys.path.insert(0, packages)
        if kind == "pdf":
            import pypdfium2  # noqa: F401  Load the library before limits apply.
    restrict()
    data = sys.stdin.buffer.read()
    out = Writer()
    try:
        if rest and rest[0] == "render":
            result = render(data, rest[1], [int(page) for page in rest[2].split(",")])
        else:
            result = {"text": lambda: text_file(data, out, False), "markdown": lambda: text_file(data, out, True), "table": lambda: table_file(data, out),
                      "word": lambda: word_file(data, out), "excel": lambda: excel_file(data, out), "slides": lambda: slides_file(data, out),
                      "pdf": lambda: pdf_file(data, out)}[kind]()
    except Unreadable as error:
        result = dict(error=str(error))
    except (expat.ExpatError, zlib.error, BadZipFile, ValueError, IndexError, KeyError, EOFError, NotImplementedError, RecursionError, MemoryError):
        result = dict(error="The file is damaged or uses a feature Core cannot read.")
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8", "replace"))


if __name__ == "__main__":
    main()
