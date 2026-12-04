import base64
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape
from fastapi import HTTPException

_MAX_XML_BYTES = 15 * 1024 * 1024
_CELL_REF_RE = re.compile(r"^([A-Z]+)\d+$")


def _col_ref_to_idx(ref: str) -> int | None:
    match = _CELL_REF_RE.match(ref.strip().upper())
    if not match:
        return None
    col_str = match.group(1)
    idx = 0
    for ch in col_str:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _col_idx_to_letters(idx: int) -> str:
    n = idx + 1
    out: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def _read_zip_member(zf: zipfile.ZipFile, member: str) -> bytes:
    info = zf.getinfo(member)
    if info.file_size > _MAX_XML_BYTES:
        raise HTTPException(status_code=400, detail=f"Workbook XML part '{member}' exceeds 15MB safety limit")
    return zf.read(member)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _load_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(_read_zip_member(zf, "xl/sharedStrings.xml"))
    strings: list[str] = []
    for si in root:
        if _strip_ns(si.tag) != "si":
            continue
        text_parts = [elem.text or "" for elem in si.iter() if _strip_ns(elem.tag) == "t"]
        strings.append("".join(text_parts))
    return strings


def _resolve_first_sheet_path(zf: zipfile.ZipFile) -> str:
    names = set(zf.namelist())
    if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
        wb_root = ET.fromstring(_read_zip_member(zf, "xl/workbook.xml"))
        rels_root = ET.fromstring(_read_zip_member(zf, "xl/_rels/workbook.xml.rels"))
        rel_map: dict[str, str] = {}
        for rel in rels_root:
            if _strip_ns(rel.tag) == "Relationship":
                rid = rel.attrib.get("Id")
                target = rel.attrib.get("Target", "")
                if rid and target:
                    target = target.lstrip("/")
                    while target.startswith("../"):
                        target = target[3:]
                    if target.startswith("./"):
                        target = target[2:]
                    if not target.startswith("xl/"):
                        target = f"xl/{target}"
                    rel_map[rid] = target
        for elem in wb_root.iter():
            if _strip_ns(elem.tag) == "sheet":
                for attr_k, attr_v in elem.attrib.items():
                    if attr_k.endswith("id") and attr_v in rel_map and rel_map[attr_v] in names:
                        return rel_map[attr_v]
    for candidate in sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")):
        return candidate
    raise HTTPException(status_code=400, detail="Workbook contains no readable worksheet XML")


def decode_base64_payload(content_base64: str) -> bytes:
    """Decode raw or data-URL base64 file bytes safely."""
    raw = content_base64.strip()
    if "," in raw and raw.lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        return base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 file payload") from exc


def parse_xlsx_rows(xlsx_bytes: bytes) -> list[dict[str, str]]:
    """Parse the first worksheet of an .xlsx binary into header-keyed row dicts using stdlib XML."""
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=400, detail="Invalid .xlsx file (not a valid OOXML archive)") from exc

    with zf_ctx as zf:
        shared = _load_shared_strings(zf)
        sheet_path = _resolve_first_sheet_path(zf)
        sheet_root = ET.fromstring(_read_zip_member(zf, sheet_path))

        raw_table: list[list[str]] = []
        for row_elem in sheet_root.iter():
            if _strip_ns(row_elem.tag) != "row":
                continue
            row_cells: dict[int, str] = {}
            fallback_idx = 0
            for cell in row_elem:
                if _strip_ns(cell.tag) != "c":
                    continue
                ref = cell.attrib.get("r", "")
                col_idx = _col_ref_to_idx(ref) if ref else None
                if col_idx is None:
                    col_idx = fallback_idx
                fallback_idx = col_idx + 1

                ctype = cell.attrib.get("t", "")
                val = ""
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in cell.iter() if _strip_ns(t.tag) == "t")
                else:
                    v_elem = next((ch for ch in cell if _strip_ns(ch.tag) == "v"), None)
                    raw_v = (v_elem.text or "") if v_elem is not None else ""
                    if ctype == "s" and raw_v:
                        try:
                            idx = int(raw_v)
                            val = shared[idx] if 0 <= idx < len(shared) else raw_v
                        except ValueError:
                            val = raw_v
                    elif ctype == "b":
                        val = "1" if raw_v.strip() == "1" else "0"
                    else:
                        val = raw_v
                row_cells[col_idx] = val.strip()

            if row_cells and any(row_cells.values()):
                max_col = max(row_cells.keys())
                raw_table.append([row_cells.get(i, "") for i in range(max_col + 1)])

    if not raw_table:
        raise HTTPException(status_code=400, detail="Excel worksheet has no rows")

    headers = [h.strip() for h in raw_table[0]]
    if not any(headers):
        raise HTTPException(status_code=400, detail="Excel worksheet header row is empty")

    out_rows: list[dict[str, str]] = []
    for data_row in raw_table[1:]:
        if not any(data_row):
            continue
        row_dict: dict[str, str] = {}
        for idx, hdr in enumerate(headers):
            if hdr:
                row_dict[hdr] = data_row[idx] if idx < len(data_row) else ""
        out_rows.append(row_dict)
    return out_rows


def build_minimal_xlsx_bytes(headers: list[str], rows: list[list[str]]) -> bytes:
    """Create a valid pure-Python .xlsx workbook using inline XML strings."""
    all_rows = [headers] + rows
    row_xml_parts: list[str] = []
    for r_num, row_vals in enumerate(all_rows, start=1):
        cells_xml: list[str] = []
        for c_idx, cell_val in enumerate(row_vals):
            ref = f"{_col_idx_to_letters(c_idx)}{r_num}"
            safe = escape(str(cell_val or ""))
            cells_xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{safe}</t></is></c>')
        row_xml_parts.append(f'<row r="{r_num}">{"".join(cells_xml)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml_parts)}</sheetData>'
        "</worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="SmartLM Shipments" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()
