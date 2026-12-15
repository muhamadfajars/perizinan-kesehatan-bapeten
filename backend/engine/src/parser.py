import pymupdf
import pdfplumber

from .extraction.general_info import (
    extract_general_info,
)

from .extraction.technical_tables import (
    is_personnel_table,
    parse_personnel_table,
    is_equipment_table,
    parse_equipment_table,
    is_equipment_continuation_table,
    parse_equipment_continuation_table,
    is_radiation_instrument_table,
    parse_radiation_instrument_table,
)


def extract_full_text(pdf_path):
    from .extraction.document_reader import read_pages

    return "\n".join(page["text"] for page in read_pages(pdf_path, min_chars=70))


def parse_application(pdf_path):
    full_text = extract_full_text(pdf_path)

    result = {
        "general": extract_general_info(full_text),
        "personnel": [],
        "equipment": [],
        "radiation_instruments": [],
    }
    from .extraction.form_administration import (
        extract_administration,
        administration_from_table,
        administration_documents_from_table,
    )

    result["administration"] = extract_administration(full_text)
    admin_table_documents = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()

            for table in tables:
                if not table:
                    continue

                table_docs = administration_documents_from_table(table)
                if table_docs:
                    admin_table_documents.extend(table_docs)

                admin = administration_from_table(table)
                if admin:
                    result["administration"]["proteksi"] = admin

                management = administration_from_table(table, "manajemen")
                if management:
                    result["administration"]["manajemen"] = management

                maintenance = administration_from_table(table, "perawatan")
                if maintenance:
                    result["administration"]["perawatan"] = maintenance

                if is_personnel_table(table):
                    result["personnel"].extend(parse_personnel_table(table))

                    continue

                if is_equipment_table(table):
                    result["equipment"].extend(parse_equipment_table(table))

                    continue

                if is_equipment_continuation_table(table):
                    result["equipment"].extend(parse_equipment_continuation_table(table))

                    continue

                if is_radiation_instrument_table(table):
                    result["radiation_instruments"].extend(parse_radiation_instrument_table(table))

                    continue

    if admin_table_documents:
        result["administration"]["documents"] = admin_table_documents

    if not result["equipment"]:
        # A scanned table requires an independently validated OCR-table parser.
        # Refuse a false success: the text OCR is still useful for general info.
        result.setdefault("warnings", []).append(
            "Tabel peralatan tidak terdeteksi. Jika Formulir berupa scan, "
            "hasil OCR teks belum cukup untuk menyimpulkan data alat; perlu pemeriksaan tabel."
        )
    return result
