"""Read only main-body paragraph text. No archive extraction, macros, or link resolution."""
from io import BytesIO
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
from zlib import error as CompressionError

from .contracts import AppError

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main "
MAX_ARCHIVE = 1_900_000
MAX_XML = 4_000_000


def word_text(payload: bytes) -> str:
    def reject(*args):
        raise AppError("Use an unencrypted DOCX with standard Word paragraphs and no embedded DTD.",422)

    if len(payload)>MAX_ARCHIVE:
        raise AppError("Choose a DOCX under 1.9 MB.",413)
    try:
        with ZipFile(BytesIO(payload)) as archive:
            parts=[i for i in archive.infolist() if i.filename=="word/document.xml"]
            if len(parts)!=1 or len(archive.infolist())>2048:
                reject()
            part=parts[0]
            if part.file_size>MAX_XML or part.flag_bits&1 or part.compress_type not in (ZIP_STORED,ZIP_DEFLATED):
                reject()
            with archive.open(part) as source:
                xml=source.read(MAX_XML+1)
        if len(xml)>MAX_XML:
            reject()

        out=[]
        stack=[]
        skip=0
        count=0
        def start(name,attrs):
            nonlocal skip,count
            count+=1
            if len(stack)>96 or count>100000:
                reject()
            stack.append(name)
            if skip or name in (WORD+"del",WORD+"moveFrom",WORD+"drawing",WORD+"object"):
                skip+=1
            elif name in (WORD+"tab",WORD+"br",WORD+"cr"):
                out.append("\t" if name==WORD+"tab" else "\n")

        def end(name):
            nonlocal skip
            if skip:
                skip-=1
            elif name==WORD+"p":
                out.append("\n")
            stack.pop()

        def text(data):
            if not skip and stack and stack[-1]==WORD+"t" and WORD+"body" in stack:
                out.append(data)

        parser=expat.ParserCreate(namespace_separator=" ")
        parser.StartDoctypeDeclHandler=reject
        parser.ExternalEntityRefHandler=reject
        parser.StartElementHandler=start
        parser.EndElementHandler=end
        parser.CharacterDataHandler=text
        parser.Parse(xml,True)
        result="".join(out).strip()
    except (BadZipFile,expat.ExpatError,CompressionError,ValueError,EOFError,NotImplementedError):
        reject()
    if not result:
        raise AppError("No supported body text found. Scanned images require OCR.",422)
    if len(result.encode())>250000:
        raise AppError("The extracted text exceeds 250 KB. Split the document into sections.",413)
    return result
