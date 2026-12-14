from io import BytesIO
import unittest

from openpyxl import load_workbook

from cla_builder import build_cla
from main import load_config
from report_data import Report
from report_merge import merge_reports
from rpb_builder import build_rpb
from test_merge import fixture


def reopen(book):
    data = BytesIO()
    book.save(data)
    data.seek(0)
    return load_workbook(data)


class ReportHeaderTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(None)
        self.raw = fixture('AAAAAAAAAAAAAAAA', 'Vengeful Elements', start=1797269700000)
        self.raw['metadata']['title'] = 'Hyjal Summit — Progression'
        self.raw['metadata']['masterData']['actors'][1]['name'] = 'Kirozz Fkennedy'

    def test_report_start_is_on_row_two_of_both_opening_sheets(self):
        report = Report(self.raw, self.config)
        for book in (build_rpb(report), build_cla(report, self.config)):
            with self.subTest(sheet=book.active.title):
                sheet = reopen(book).active
                self.assertEqual(sheet['A2'].value, 'Hyjal Summit — Progression | Mon, 2026-12-14 17:35 UTC')
                self.assertEqual(sheet['A2'].data_type, 's')
                self.assertIsNotNone(sheet['A3'].value)
        sheet = reopen(build_cla(report, self.config)).active
        self.assertEqual(sheet['E5'].value, 'Player')
        self.assertEqual({sheet['E6'].value, sheet['E7'].value}, {'Vengeful Elements', 'Kirozz Fkennedy'})
        self.assertEqual(sheet['E3'].hyperlink.location, "'gear issues'!A7")
        self.assertEqual(sheet['A7'].value, 'Player filters')
        self.assertEqual(sheet.freeze_panes, 'F6')

    def test_general_keeps_full_names_on_one_line_in_all_profiles(self):
        for era, host in ((7, 'forever.warcraftlogs.com'), (3, 'fresh.warcraftlogs.com'),
                          (99, 'www.warcraftlogs.com')):
            with self.subTest(era=era):
                self.raw['host'] = host
                self.raw['metadata']['masterData']['gameVersion'] = era
                sheet = reopen(build_rpb(Report(self.raw, self.config)))['General']
                self.assertEqual({cell.value for cell in sheet[1][1:]}, {'Vengeful Elements', 'Kirozz Fkennedy'})
                self.assertEqual(sheet.freeze_panes, 'B3' if era != 99 else 'B5')
                for cell in sheet[1][1:]:
                    self.assertFalse(cell.alignment.wrap_text)
                    self.assertTrue(cell.alignment.shrink_to_fit)
                    self.assertGreater(sheet.column_dimensions[cell.column_letter].width, len(cell.value))
                    self.assertEqual(cell.fill.patternType, 'solid')

    def test_merged_opening_sheets_show_both_original_starts(self):
        other = fixture('BBBBBBBBBBBBBBBB', 'Other', start=1797356100000)
        other['metadata']['title'] = 'Hyjal Summit — Cleanup'
        report = Report(merge_reports(self.raw, other, 2981), self.config)
        expected = ('Team A: Hyjal Summit — Progression | Mon, 2026-12-14 17:35 UTC\n'
                    'Team B: Hyjal Summit — Cleanup | Tue, 2026-12-15 17:35 UTC')
        for book in (build_rpb(report), build_cla(report, self.config)):
            with self.subTest(sheet=book.active.title):
                self.assertEqual(reopen(book).active['A2'].value, expected)
