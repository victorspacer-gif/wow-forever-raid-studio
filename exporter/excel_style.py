"""Shared Excel formatting for the two reports."""

from copy import copy
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from math import ceil
from textwrap import wrap

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PERCENT = "0.0%"
DATE = "mmm d, yyyy hh:mm:ss"
ELAPSED = "[h]:mm:ss"
INTEGER = "#,##0"


@lru_cache(maxsize=None)
def solid(rgb):
    return PatternFill("solid", fgColor=f"FF{rgb}")


def paint(cell, fill=None, font=None, bold=None, italic=None):
    if fill:
        cell.fill = solid(fill)
    if font is not None or bold is not None or italic is not None:
        updated = copy(cell.font)
        if font is not None:
            updated.color = f"FF{font}"
        if bold is not None:
            updated.bold = bold
        if italic is not None:
            updated.italic = italic
        cell.font = updated


def put(sheet, row, col, value, fmt=None):
    cell = sheet.cell(row, col)
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32767]
        cell.data_type = "s"
    else:
        cell.value = value
    if fmt:
        cell.number_format = fmt
    return cell


def write_row(sheet, row, values, col=1):
    for position, value in enumerate(values, col):
        if value is not None:
            put(sheet, row, position, value)


def report_header(sheet, report, *, end_column=1):
    """Label the opening sheet with the original log start(s), not export time."""
    def caption(title, start):
        return f"{title} | {start:%a, %Y-%m-%d %H:%M} UTC"

    merge = report.raw.get("merge") or {}
    if sources := merge.get("sources"):
        label = "Log" if merge.get("same_team") else "Team"
        text = "\n".join(
            f"{label} {source['team']}: " + caption(source.get("title") or source["code"],
                                                 datetime.fromtimestamp(source["start"] / 1000, UTC))
            for source in sources
        )
    else:
        text = caption(report.meta.get("title") or report.zone, report.date)
        if (zone := report.raw.get("zone_scope")) is not None:
            text += f" | Zone {zone}"
    if end_column > 1:
        sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=end_column)
    cell = put(sheet, 2, 1, text)
    cell.font = Font(name="Arial", size=10, bold=True, color="FF17365D")
    cell.fill = solid("EAF1F8")
    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    width = sum(sheet.column_dimensions[get_column_letter(col)].width for col in range(1, end_column + 1))
    lines = sum(max(1, len(wrap(line, max(8, int(width * 0.85))))) for line in cell.value.splitlines())
    sheet.row_dimensions[2].height = min(409, 15 * lines + 6)


def readability(sheet, freezes=None, headers=(), sections=(), width_limits=None, auto_filter=None):
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = freezes
    if auto_filter:
        sheet.auto_filter.ref = auto_filter
    width_limits = width_limits or {}
    widths = {}
    for col in sheet.iter_cols():
        populated = [cell for cell in col if cell.value is not None]
        if not populated:
            continue
        num = col[0].column
        width = max(10, max(max(len(line) for line in str(cell.value).split("\n"))
                            for cell in populated) + 3)
        low, high = width_limits.get(num, width_limits.get("default", (12, 42)))
        widths[num] = min(high, max(low, width))
        sheet.column_dimensions[get_column_letter(num)].width = widths[num]
    for cells in sheet.iter_rows():
        lines = 1
        for cell in cells:
            if cell.value is None:
                continue
            row = cell.row
            value = cell.value
            header = row in headers and (not isinstance(headers, dict) or cell.column >= headers[row])
            section = row in sections
            text = isinstance(value, str)
            color = cell.font.color
            cell.font = Font(name="Calibri", size=11, color=color if color and color.type == "rgb" else "FF000000",
                             bold=header or section or cell.font.bold)
            cell.alignment = Alignment(horizontal="center" if header else ("left" if text else "right"),
                                       vertical="center", wrap_text=True)
            if cell.number_format == "General":
                if isinstance(value, datetime):
                    cell.number_format = DATE
                elif isinstance(value, timedelta):
                    cell.number_format = ELAPSED
                elif isinstance(value, int) and not isinstance(value, bool):
                    cell.number_format = INTEGER
            if text:
                width = max(6, widths.get(cell.column, 12) - 2)
                lines = max(lines, sum(max(1, ceil(len(line) / width)) for line in value.split("\n")))
        if lines > 1:
            sheet.row_dimensions[cells[0].row].height = min(409, 15 * lines + 5)


def color_rule(sheet, range_, condition, fill=None, font=None):
    sheet.conditional_formatting.add(range_, FormulaRule(
        formula=[condition], fill=solid(fill) if fill else None,
        font=Font(color=f"FF{font}") if font else None, stopIfTrue=True,
    ))


def numeric_bands(sheet, range_, bands, *, operator=">=", use_font=False):
    first = range_.split(":")[0]
    for limit, rgb in bands:
        condition = f"AND(ISNUMBER({first}),{first}{operator}{limit})"
        color_rule(sheet, range_, condition, **({"font": rgb} if use_font else {"fill": rgb}))
