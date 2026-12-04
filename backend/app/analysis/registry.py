from __future__ import annotations


from .rows import _row
from .programs import _supp
from .equipment import _functional, _import
from .personnel import _personnel
from .labels import _label
from .constants import SUPP
from ..protection.service import evaluate as evaluate_protection

from ..management.service import evaluate as evaluate_management
from ..maintenance.service import evaluate as evaluate_maintenance
from ..quality_hybrid import evaluate as evaluate_quality
from ..calibration_hybrid import evaluate as evaluate_calibration
from ..conformity_hybrid import evaluate as evaluate_conformity
from ..specification_hybrid import evaluate as evaluate_specification
from ..technical_hybrid import evaluate as evaluate_technical


def _placeholder_category(doc, application, reference):
    return [
        _row(
            "Status Evaluasi",
            "",
            "Kategori terdeteksi (evaluator belum diaktifkan)",
            status="INFO",
            note="Ekstraksi dan pencocokan otomatis untuk kategori kesehatan ini akan ditambahkan pada tahap berikutnya.",
            document_id=doc.get("id"),
        )
    ]


HANDLERS = {
    **{k: _supp for k in SUPP},
    "fungsi": _functional,
    "mutu": evaluate_quality,
    "kalibrasi": evaluate_calibration,
    "kesesuaian": evaluate_conformity,
    "perawatan": evaluate_maintenance,
    "teknis": evaluate_technical,
    "personel": _personnel,
    "spesifikasi": evaluate_specification,
    "impor": _import,
    "label": _label,
    "proteksi": evaluate_protection,
    "manajemen": evaluate_management,
}
