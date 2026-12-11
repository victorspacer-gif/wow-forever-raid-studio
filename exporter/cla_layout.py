"""Fixed-width tables and alignment for the legacy CLA layout."""

from datetime import datetime, timedelta
from textwrap import wrap

from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.hyperlink import Hyperlink

from excel_style import DATE, ELAPSED, INTEGER, paint


def jump(sheet, address, target, text):
    cell = sheet[address]
    cell.value = text
    cell.hyperlink = Hyperlink(ref=address, location=f"'{sheet.title}'!{target}")
    paint(cell, font="1155CC", bold=True)


def cla_layout(sheet, widths, freeze, *, headers=(), center=(), right=(), merges=()):
    sheet.freeze_panes = freeze
    sheet.sheet_view.showGridLines = False
    sheet.sheet_format.defaultRowHeight = 16.5
    for column, width in widths.items():
        sheet.column_dimensions[get_column_letter(column)].width = width
    merged_widths = {}
    tall_merges = set()
    for address in merges:
        area = CellRange(address)
        anchor = (area.min_row, area.min_col)
        merged_widths[anchor] = sum(widths[col] for col in range(area.min_col, area.max_col + 1))
        if area.min_row < area.max_row:
            tall_merges.add(anchor)
        sheet.merge_cells(address)

    heading = [CellRange(address) for address in headers]
    centered = [CellRange(address) for address in center]
    right_aligned = [CellRange(address) for address in right]
    bottom = Border(bottom=Side(style="thin", color="FFD9D9D9"))
    for row in sheet.iter_rows():
        lines = 1
        for cell in row:
            if cell.value is None:
                continue
            coord = cell.coordinate
            header = any(coord in area for area in heading)
            horizontal = ("right" if any(coord in area for area in right_aligned) else
                          "center" if header or any(coord in area for area in centered) else "left")
            color = cell.font.color
            shrink = cell.alignment.shrinkToFit
            cell.font = Font(name="Arial", size=9 if shrink else 10, bold=header or cell.font.bold,
                             italic=cell.font.italic,
                             color=color if color and color.type == "rgb" else "FF000000",
                             underline="single" if cell.hyperlink else None)
            cell.alignment = Alignment(horizontal=horizontal, vertical="center", wrap_text=not shrink,
                                       shrink_to_fit=shrink, indent=1 if horizontal == "right" else 0)
            if isinstance(cell.value, datetime):
                cell.number_format = DATE
            elif isinstance(cell.value, timedelta):
                cell.number_format = ELAPSED
            elif isinstance(cell.value, int) and cell.number_format == "General":
                cell.number_format = INTEGER
            if header:
                cell.border = bottom
            anchor = (cell.row, cell.column)
            if isinstance(cell.value, str) and not shrink and anchor not in tall_merges:
                width = int(merged_widths.get(anchor, widths.get(cell.column, 16)))
                lines = max(lines, sum(max(1, len(wrap(text, max(width - 2, 8)))) for text in cell.value.splitlines()))
        if lines > 1:
            sheet.row_dimensions[row[0].row].height = min(409, 13 * lines + 5)
