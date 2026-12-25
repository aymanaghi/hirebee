"""Extract draft text locally. No upload is persisted or sent to OpenAI."""
from io import BytesIO
from pathlib import PurePath
from zipfile import ZipFile

MAX_UPLOAD = 2 * 1024 * 1024
MAX_TEXT = 15000


class DocumentError(ValueError):
    pass


def extract_document(filename, raw):
    if not raw or len(raw) > MAX_UPLOAD:
        raise DocumentError("Choose a nonempty file under 2 MB")
    suffix = PurePath(filename or "").suffix.lower()
    try:
        if suffix == ".txt":
            text = raw.decode("utf-8-sig")
        elif suffix == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(BytesIO(raw), strict=True)
            if reader.is_encrypted or len(reader.pages) > 12:
                raise DocumentError("Use an unencrypted PDF with at most 12 pages")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        elif suffix == ".docx":
            from docx import Document
            with ZipFile(BytesIO(raw)) as archive:
                files = archive.infolist()
                if len(files) > 200 or sum(x.file_size for x in files) > 20 * 1024 * 1024:
                    raise DocumentError("DOCX exceeds the expanded size limit")
            document = Document(BytesIO(raw))
            text = "\n".join([p.text for p in document.paragraphs] +
                [cell.text for table in document.tables for row in table.rows for cell in row.cells])
        else:
            raise DocumentError("Use a PDF, DOCX or UTF-8 TXT file")
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError("The file could not be read. Try a UTF-8 text file.") from exc
    text = text.replace("\x00", "").strip()
    if not text:
        raise DocumentError("No readable text was found. Scanned PDFs require OCR first.")
    return {"text": text[:MAX_TEXT], "truncated": len(text) > MAX_TEXT}
