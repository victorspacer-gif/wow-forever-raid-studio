"""Visual grammar sampled from the legacy Naxxramas RPB, not its rules."""
from math import ceil

from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

from excel_style import INTEGER, paint


RULE = Side(style="thin", color="FFCCCCCC")
SEPARATOR = Side(style="thin", color="FF888888")
GRID = Border(left=RULE, right=RULE, top=RULE, bottom=RULE)
CLASS_GRID = Border(left=SEPARATOR, right=RULE, top=RULE, bottom=RULE)
BAND = Border(top=RULE, bottom=RULE)


def legacy_matrix(sheet, *, ability_columns=(), sections=(), detail_rows=(), freeze="B2"):
    """Keep the roster dense, with wide labels and explicit grids on data cells."""
    sheet.freeze_panes = freeze
    sheet.sheet_view.showGridLines = False
    sheet.sheet_format.defaultRowHeight = 15.75
    sheet.row_dimensions[1].height = 19.5
    ability_columns = set(ability_columns)
    widths = {}
    for col in range(1, sheet.max_column + 1):
        header = sheet.cell(1, col).value or ""
        widths[col] = (42 if col == 1 else 40.13 if col in ability_columns else
                       min(21, max(9.38, len(str(header)) + 1.5)))
        sheet.column_dimensions[get_column_letter(col)].width = widths[col]
    for cells in sheet.iter_rows():
        row = cells[0].row
        section, detail = row in sections, row in detail_rows
        if not section and not any(cell.value is not None for cell in cells):
            continue  # White spacing between sections and class blocks.
        lines = 1
        for cell in cells:
            col = cell.column
            ability = col in ability_columns
            label = col == 1 or ability
            if section:
                paint(cell, "F3F3F3")
                cell.border = BAND
            elif col > 1 and (cell.value is not None or not ability_columns):
                cell.border = CLASS_GRID if ability else GRID
            color = cell.font.color
            bold = (row == 1 and cell.value is not None) or (section and label) or cell.font.bold
            cell.font = Font(name="Arial", size=11 if row == 1 and not label else 8 if detail else 10,
                             bold=bold, color=color)
            cell.alignment = Alignment(horizontal="right" if col == 1 else "left" if ability else "center",
                                       vertical="top" if detail else "center", wrap_text=True)
            if cell.number_format == "General" and isinstance(cell.value, int) and not isinstance(cell.value, bool):
                cell.number_format = INTEGER
            if isinstance(cell.value, str):
                usable_width = max(6, widths[col] - 1)
                lines = max(lines, sum(max(1, ceil(len(line) / usable_width)) for line in cell.value.split("\n")))
        if lines > 1:
            sheet.row_dimensions[row].height = min(409, (12 if detail else 15.75) * lines + 3)
