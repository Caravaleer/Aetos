"""Write the blank labelling workbook from ``fixtures/labelled_set.json``.

    python -m evals.make_labelling_sheet

Refuses to overwrite a sheet that already contains labels.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

EVAL_DIR = Path(__file__).resolve().parent
FIXTURE = EVAL_DIR / "fixtures" / "labelled_set.json"
SHEET_PATH = EVAL_DIR / "labels" / "labelling_sheet.xlsx"

COLUMNS = [  # header, width, is_input
    ("#", 5, False),
    ("Topic", 16, False),
    ("Title", 34, False),
    ("Abstract", 90, False),
    ("arXiv link", 14, False),
    ("TRL applies? (Y/N)", 11, True),
    ("TRL (1-9)", 9, True),
    ("Key technologies (; separated, max 5)", 34, True),
    ("Confidence (H/M/L)", 11, True),
    ("Notes", 24, True),
    ("arXiv id", 30, False),
]
INPUT_COLS = "FGHIJ"
FONT = "Arial"
YELLOW = PatternFill("solid", start_color="FFF2CC")
HEADER_FILL = PatternFill("solid", start_color="1F2937")
THIN = Side(style="thin", color="D0D5DD")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP_TOP = Alignment(wrap_text=True, vertical="top")


def _has_labels(path: Path) -> bool:
    if not path.exists():
        return False
    ws = load_workbook(path, read_only=True)["Labels"]
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=10, values_only=True):
        if any(value not in (None, "") for value in row):
            return True
    return False


def _instructions(wb: Workbook) -> None:
    ws = wb.active
    ws.title = "Instructions"
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 110
    rows = [
        ("AETOS labelling sheet", ""),
        ("", ""),
        ("What to edit", "Only the yellow cells in columns F-J of the Labels sheet. "
                         "Columns A-E and K are reference."),
        ("Label blind", "Do not look at the model's answers until you have finished all rows."),
        ("Full rubric", "evals/LABELLING_GUIDE.md (TRL table, when a TRL does not apply, "
                        "technology naming)."),
        ("", ""),
        ("Column", "What to enter"),
        ("F  TRL applies?", "Y, or N for reviews/surveys/position papers, policy studies, "
                            "dataset-only papers."),
        ("G  TRL (1-9)", "1 theory · 2 concept · 3 proof of concept / benchmarks · 4 lab prototype · "
                         "5 real data or users · 6 realistic pilot · 7 operational prototype · 8 qualified · "
                         "9 in production. Blank if F is N."),
        ("H  Key technologies", "Up to 5 specific technologies in the abstract's wording, separated by ';'."),
        ("I  Confidence", "H clear from the abstract · M reasonable reading · L guess."),
        ("J  Notes", "Optional: anything unusual about the abstract."),
        ("", ""),
        ("Example row (format only, not a real paper)", ""),
        ("Title", "A transformer ASR system piloted with farmers in three districts"),
        ("F / G", "Y / 6"),
        ("H", "transformer; automatic speech recognition; on-device inference"),
        ("I / J", "M / Pilot with real users counts as a relevant environment"),
        ("", ""),
        ("Labelled by", ""),
    ]
    for r, (a, b) in enumerate(rows, start=1):
        ws.cell(row=r, column=1, value=a).font = Font(name=FONT, bold=bool(a and not b) or r in (1, 7))
        cell = ws.cell(row=r, column=2, value=b)
        cell.font = Font(name=FONT, bold=r == 7)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=r, column=1).alignment = Alignment(wrap_text=True, vertical="top")
    ws["A1"].font = Font(name=FONT, bold=True, size=14)
    for r in range(15, 19):
        ws.cell(row=r, column=2).fill = YELLOW


def _labels(wb: Workbook, documents: list[dict]) -> None:
    ws = wb.create_sheet("Labels")
    for col, (header, width, _is_input) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(name=FONT, bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        cell.border = BORDER
        ws.column_dimensions[cell.column_letter].width = width
    ws.row_dimensions[1].height = 42

    for r, doc in enumerate(documents, start=2):
        inputs = [None] * len(INPUT_COLS)
        values = [r - 1, doc["topic"], doc["title"], doc["abstract"], doc["url"], *inputs, doc["id"]]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=r, column=col, value=value)
            cell.font = Font(name=FONT, size=10)
            cell.alignment = WRAP_TOP
            cell.border = BORDER
            if COLUMNS[col - 1][2]:
                cell.fill = YELLOW
        link = ws.cell(row=r, column=5)
        link.value = "open"
        link.hyperlink = doc["url"]
        link.font = Font(name=FONT, size=10, color="1D4ED8", underline="single")
        ws.row_dimensions[r].height = 210

    last = len(documents) + 1
    rules = [
        (DataValidation(type="list", formula1='"Y,N"', allow_blank=True), f"F2:F{last}", "Y or N"),
        (DataValidation(type="whole", operator="between", formula1="1", formula2="9", allow_blank=True),
         f"G2:G{last}", "A whole number from 1 to 9, or blank if F is N"),
        (DataValidation(type="list", formula1='"H,M,L"', allow_blank=True), f"I2:I{last}", "H, M or L"),
    ]
    for dv, ref, message in rules:
        dv.error = message
        dv.errorTitle = "Invalid value"
        dv.prompt = message
        dv.showErrorMessage = True
        ws.add_data_validation(dv)
        dv.add(ref)
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = f"A1:K{last}"


def main() -> None:
    if _has_labels(SHEET_PATH) and "--force" not in sys.argv:
        sys.exit(f"{SHEET_PATH} already contains labels; refusing to overwrite (use --force).")
    documents = json.loads(FIXTURE.read_text(encoding="utf-8"))["documents"]
    wb = Workbook()
    _instructions(wb)
    _labels(wb, documents)
    wb.active = 1
    SHEET_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb.save(SHEET_PATH)
    print(f"Wrote {SHEET_PATH} with {len(documents)} rows")


if __name__ == "__main__":
    main()
