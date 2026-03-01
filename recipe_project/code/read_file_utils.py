import subprocess
import tempfile
from pathlib import Path
from ingredient_parsing import *

LIBREOFFICE_PATH = Path(
"C:/Program Files/LibreOffice/program/soffice.exe"
)


def read_text_file_safely(path: Path) -> str:
    """
    Read text from a file using a sequence of likely encodings.
    Avoids false UTF-16 assumptions.
    """

    # Most likely encodings, in order
    encodings = [
        "utf-8",
        "utf-8-sig",   # UTF-8 with BOM
        "cp1252",      # Windows default
        "latin-1",     # Last-resort single-byte
    ]

    for enc in encodings:
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue

    # Absolute last resort: preserve bytes, mark corruption
    return path.read_text(errors="replace")


def convert_doc_to_text(doc_path: Path, soffice_path: Path) -> str:
    """
    Convert a .doc file to plain text using LibreOffice.
    Returns extracted text.
    """

    doc_path = doc_path.resolve()
    if not doc_path.exists():
        raise FileNotFoundError(doc_path)

    if not soffice_path.exists():
        raise RuntimeError(f"LibreOffice not found: {soffice_path}")

    print(f"Converting .doc to text: {doc_path}")


    with tempfile.TemporaryDirectory() as tmpdir:
        subprocess.run(
            [
                str(soffice_path),
                "--headless",
                "--invisible",
                "--nologo",
                "--nofirststartwizard",
                "--convert-to",
                "txt:Text",
                "--outdir",
                tmpdir,
                str(doc_path),
            ],
            check=True,
            cwd=str(doc_path.parent),
        )

        # 2Build expected output path
        txt_path = Path(tmpdir) / f"{doc_path.stem}.txt"


        # 3Verify conversion succeeded
        if not txt_path.exists():
            raise RuntimeError(f"Text conversion failed: {doc_path}")

        # 4Read the text WHILE the directory exists
        text = read_text_file_safely(txt_path)

        # Return text BEFORE exiting `with`
        return text



def convert_doc_to_docx(doc_path: Path) -> Path:
    """
    Convert .doc file to .docx using LibreOffice.
    Returns path to converted .docx.
    """

    if not doc_path.exists():
        raise FileNotFoundError(doc_path)
    
    if not LIBREOFFICE_PATH.exists():
        raise RuntimeError(f"LibreOffice not found: {LIBREOFFICE_PATH}")

    print(f"Converting legacy Word file: {doc_path}")

    with tempfile.TemporaryDirectory() as tmpdir:
        subprocess.run(
            [
                str(LIBREOFFICE_PATH),
                "--headless",
                "--invisible",
                "--nologo",
                "--nofirststartwizard",
                "--convert-to",
                'docx:"MS Word 2007 XML"',
                "--outdir",
                tmpdir,
                str(doc_path),
            ],
            check=True,
            cwd=str(doc_path.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


        converted = Path(tmpdir) / (doc_path.stem + ".docx")
        if not converted.exists():
            raise RuntimeError(f"Conversion failed: {doc_path}")

        return converted