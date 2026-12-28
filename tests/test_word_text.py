from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.word_text import WORD


def document(xml):
    buf=BytesIO()
    with ZipFile(buf,"w",compression=ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml",xml)
        archive.writestr("word/header1.xml","private header")
    return buf.getvalue()


def test_extract_body_only(tmp_path):
    xml=f'<w:document xmlns:w="{WORD.strip()}"><w:body><w:p><w:r><w:t>Héllo </w:t></w:r><w:r><w:t>world</w:t></w:r></w:p><w:del><w:t>Deleted</w:t></w:del><w:p><w:t>Next</w:t></w:p></w:body></w:document>'
    with TestClient(create_app(tmp_path/"word.db"),base_url="http://localhost") as api:
        def convert(data):
            return api.post("/api/documents/word-text",content=data)
        assert convert(document(xml)).json()=="Héllo world\nNext"
        assert api.get("/api/conversations").json()==[]
        assert convert(document("<!DOCTYPE doc>"+xml)).status_code==422
        assert convert(b"bad").status_code==422
        assert convert(document(xml.replace("Next","X"*250001))).status_code==413
        assert convert(document(xml.replace("Next","X"*4000001))).status_code==422
        assert convert(b"x"*1900001).status_code==413
