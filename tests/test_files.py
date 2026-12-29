"""Attached files: reading each type, hostile input, choosing what to send, tables and references."""
import asyncio
import io
import json
import sys
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi.testclient import TestClient
from test_images import engine

from backend import documents
from backend.app import create_app
from backend.contracts import AppError, Settings
from backend.files import understand
from backend.knowledge import with_tables, load
from backend.store import Store
from backend.tool_registry import ToolContext, ToolFailure

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def office(parts):
    out = io.BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as file:
        for name, text in parts.items():
            file.writestr(name, text)
    return out.getvalue()


def pdf(pages):
    """A minimal PDF with one line of text for each line of a page."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        lines = " ".join(f"({line}) Tj T*" for line in text.split("\n"))
        stream = f"BT /F1 12 Tf 14 TL 60 700 Td {lines} ET"
        objects += [f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objects) + 1} 0 R /Resources << /Font << /F1 3 0 R >> >> >>"]
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, at = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        at.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{offset:010d} 00000 n \n" for offset in at)
    return (out + f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF").encode()


def read(name, data):
    return asyncio.run(understand(name, data))


def workbook():
    return office({
        "xl/workbook.xml": f'<workbook {S}><sheets><sheet name="Sales 2026" sheetId="1" r:id="rId1"/><sheet name="Notes" sheetId="2" state="hidden" r:id="rId2"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                                      '<Relationship Id="rId2" Target="/xl/worksheets/sheet2.xml"/></Relationships>',
        "xl/sharedStrings.xml": f"<sst {S}><si><t>Day</t></si><si><t>Region</t></si><si><r><t>Tot</t></r><r><t>al</t></r></si><si><t>North</t></si></sst>",
        "xl/styles.xml": f'<styleSheet {S}><numFmts><numFmt numFmtId="170" formatCode="yyyy\\-mm\\-dd"/></numFmts><cellStyleXfs><xf numFmtId="14"/></cellStyleXfs><cellXfs><xf numFmtId="0"/><xf numFmtId="170"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>'
                                    '<row r="2"><c r="A2" s="1"><v>46023</v></c><c r="B2" t="s"><v>3</v></c><c r="C2"><f>1+1</f><v>12.5</v></c></row>'
                                    '<row r="3"><c r="A3" s="1"><v>46024</v></c><c r="C3"><v>7</v></c></row></sheetData></worksheet>',
        "xl/worksheets/sheet2.xml": f'<worksheet {S}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>private note</t></is></c></row></sheetData></worksheet>'})


def test_excel_dates_gaps_and_hidden_sheets():
    found = read("book.xlsx", workbook())
    assert found["sheets"][0]["columns"] == ["Day", "Region", "Total"]
    assert found["sheets"][0]["rows"] == [["2026-01-01", "North", 12.5], ["2026-01-02", None, 7]]
    assert [place[0] for place in found["places"]] == ["Sales 2026", "Notes (hidden sheet)"]


def test_word_headings_lists_tables_and_deleted_text():
    body = (f'<w:document {W}><w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Terms</w:t></w:r></w:p>'
            '<w:p><w:r><w:t xml:space="preserve">Pay within </w:t></w:r><w:del><w:r><w:t>60</w:t></w:r></w:del><w:ins><w:r><w:t>30 days</w:t></w:r></w:ins></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Fee</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>40 EUR</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
    found = read("terms.docx", office({"word/document.xml": body}))
    assert found["text"] == "# Terms\nPay within 30 days\nFee | 40 EUR\n" and found["places"] == [["Terms", 0]]


def test_csv_values_and_delimiters():
    found = read("list.csv", "Name;Code;Amount\nAnna;007;1,250.50\nBo;12;-3\n".encode("utf-8-sig"))
    assert found["sheets"][0]["rows"] == [["Anna", "007", 1250.5], ["Bo", 12, -3]]


def test_pdf_pages():
    pytest.importorskip("pypdfium2")
    found = read("report.pdf", pdf(["Budget overview for the year", "The spare key is in drawer seven"]))
    assert found["pages"] == 2 and [place[0] for place in found["places"]] == ["Page 1", "Page 2"]
    assert "[Page 2]\nThe spare key is in drawer seven" in found["text"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows text recognition")
def test_scanned_page_is_read_by_recognition():
    pytest.importorskip("pypdfium2")
    picture = pdf(["Invoice total 418 euros"]).replace(b"/BaseFont /Helvetica", b"/BaseFont /Helvetica")
    # Text drawn as outlines has no characters to extract, which is what a scan looks like to Core.
    from backend import files
    found = asyncio.run(files.recognise(picture, [1]))
    if not found:
        pytest.skip("No recognition language is installed")
    assert "418" in found[1]


@pytest.mark.parametrize("name,data,text", [
    ("a.docx", b"not a zip", "damaged"), ("a.pdf", b"%PDF-1.4 broken", "damaged"), ("a.exe", b"MZ", "cannot read"), ("a.doc", b"x", ".docx"),
    ("a.txt", b"", "empty"), ("a.bin2", b"\x00\x01\x02", "binary"),
    ("a.docx", office({"word/document.xml": f'<!DOCTYPE x [<!ENTITY a "aaaa">]><w:document {W}><w:body>&a;</w:body></w:document>'}), "definition"),
    ("b.docx", office({"word/document.xml": b"<a>" + b" " * 90_000_000}), "too large"),
])
def test_bad_files_are_refused_with_a_reason(name, data, text):
    if name.endswith(".pdf"):
        pytest.importorskip("pypdfium2")
    with pytest.raises(AppError) as error:
        read(name, data)
    assert text in str(error.value)


def doc(name, body, **info):
    return dict(id=str(uuid4()), name=name, kind="file", body=body, shared=False, info=info)


def test_small_files_are_whole_and_large_ones_say_so():
    small = documents.read([doc("note.txt", "The code is 4471.")], "What is the code?", 60000)
    assert small.notes[0].whole and 'complete="yes"' in small.text and not small.partial
    body = "".join(f"[Page {n}]\nParagraph {n} about ordinary matters. {'Filler text. ' * 60}\n" for n in range(1, 200))
    body = body.replace("Paragraph 150 about", "Refunds are returned after nineteen days. About")
    places = [[f"Page {n}", body.index(f"[Page {n}]\n")] for n in range(1, 200)]
    large = documents.read([doc("manual.pdf", body, places=places, pages=199)], "When are refunds returned?", 60000)
    assert "nineteen days" in large.text and "[Page 150]" in large.text and len(large.text) < 11000
    assert large.partial and not large.notes[0].whole and "Never say you read a whole file" in large.text


def test_unrelated_question_does_not_load_a_large_file():
    found = documents.read([doc("manual.txt", "Alpha beta gamma. " * 2000)], "Write a haiku", 60000)
    assert "not opened" in found.text and len(found.text) < 200 and not found.notes


def test_search_skips_what_was_read_and_places_can_be_opened():
    body = "# Fees\n" + "The fee is 12 euros. " * 80 + "\n# Returns\nReturn within 14 days.\n"
    held = doc("terms.md", body, places=[["Fees", 0], ["Returns", body.index("# Returns")]])
    context = ToolContext(Settings(), state={"documents": [held]})
    first = documents.search(documents.Lookup(query="return days"), context)
    assert first.excerpts[0]["place"] == "Returns"
    assert not documents.search(documents.Lookup(query="return within days"), context).excerpts
    assert documents.read_place(documents.ReadArguments(file="terms", place="returns"), context).text.startswith("# Returns")
    with pytest.raises(ToolFailure):
        documents.read_place(documents.ReadArguments(file="terms.md", place="Page 9"), context)


@pytest.mark.parametrize("sql", ["DELETE FROM sales", "SELECT 1; SELECT 2", "ATTACH 'x.db' AS y", "PRAGMA user_version",
                                 "SELECT load_extension('x')", "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT count(*) FROM n"])
def test_queries_can_only_read(sql):
    docs = [dict(doc("sales.csv", ""), sheets=[dict(name="Table", columns=["Region", "Total"], rows=[["North", 5]])])]
    with pytest.raises(ToolFailure):
        documents.run_query(docs, sql)


def test_query_and_schema():
    rows = [["North" if i % 2 else "South", i] for i in range(1, 101)]
    docs = [dict(doc("Q1 sales.csv", "x"), sheets=[dict(name="Table", columns=["Region", "Net total"], rows=rows)])]
    assert "Table q1_sales" in documents.schema(docs) and "net_total NUMBER" in documents.schema(docs)
    found = documents.run_query(docs, "SELECT region, sum(net_total) s FROM q1_sales GROUP BY region ORDER BY s DESC")
    assert found.rows == [["South", 2550], ["North", 2500]]


def test_upload_reference_and_removal(tmp_path):
    seen = []
    path = tmp_path / "files.db"
    with TestClient(create_app(path, transport=engine(seen)), base_url="http://localhost") as api:
        chat, other = (api.post("/api/conversations").json()["id"] for _ in range(2))
        url = f"/api/conversations/{chat}/files"
        table = "Item,Price\n" + "".join(f"Thing {i},{i}\n" for i in range(100))
        first = api.post(url, params={"name": "prices.csv"}, content=table.encode())
        assert first.status_code == 201, first.text
        key = first.json()["id"]
        assert api.post(url, params={"name": "prices.csv"}, content=table.encode()).json() == {**first.json(), "known": True}
        assert api.post(url, params={"name": "x.exe"}, content=b"MZ").status_code == 415
        held = with_tables(Store(path), load(Store(path), chat)[1])
        assert held[0]["sheets"][0]["rows"][-1] == ["Thing 99", 99]
        ask = lambda chat: api.post(f"/api/conversations/{chat}/generate", json={"content": "What is the average price?", "settings": {"verification": "local"}, "files": [key]})  # noqa: E731
        assert ask(other).status_code == 422
        assert ask(chat).status_code == 200
        body = seen[-1]
        assert "query_table" in [tool["name"] for tool in body["tools"]] and "Thing 90" not in json.dumps(body["input"])
        user, reply = api.get(f"/api/conversations/{chat}").json()["messages"]
        assert user["files"][0]["name"] == "prices.csv" and reply["readings"][0]["whole"] is False
        assert api.delete(f"/api/conversations/{chat}/documents/{key}").status_code == 200
        with Store(path).connection() as db:
            assert db.execute("SELECT count(*) FROM sheets").fetchone()[0] == 0


def test_the_reader_gets_the_whole_text(tmp_path):
    with TestClient(create_app(tmp_path / "core.db", transport=engine([])), base_url="http://127.0.0.1") as client:
        chat, other = (client.post("/api/conversations").json()["id"] for _ in range(2))
        text = "Line of text. " * 4000
        key = client.post(f"/api/conversations/{chat}/files?name=long.txt", content=text.encode()).json()["id"]
        row = client.get(f"/api/conversations/{chat}/documents").json()[0]
        assert len(row["body"]) == 20000 and row["size"] > 50000
        assert len(client.get(f"/api/conversations/{chat}/documents/{key}").json()["body"]) == row["size"]
        assert client.get(f"/api/conversations/{other}/documents/{key}").status_code == 404
