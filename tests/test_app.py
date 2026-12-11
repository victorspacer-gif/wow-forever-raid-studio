import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest

from app import RaidStudio
from service import make_request, inspect_pair, generate


class RequestTests(unittest.TestCase):
    def test_merge_rejects_same_report_even_when_url_filter_differs(self):
        with self.assertRaisesRegex(ValueError,'different report IDs'):
            make_request('AAAAAAAAAAAAAAAA','https://forever.warcraftlogs.com/reports/AAAAAAAAAAAAAAAA#fight=2','',True,False,Path('.'),Path('.'))

    def test_bare_ids_resolve_to_forever_and_key_does_not_appear_in_repr(self):
        request=make_request('AAAAAAAAAAAAAAAA','BBBBBBBBBBBBBBBB','abcSECRET',False,False,Path('.'),Path('.'))
        self.assertEqual(request.first.host,'forever.warcraftlogs.com')
        self.assertNotIn('abcSECRET',repr(request))

    def test_offline_missing_cache_cannot_fetch(self):
        with TemporaryDirectory() as tmp:
            request=make_request('AAAAAAAAAAAAAAAA','','',True,False,Path(tmp),Path(tmp))
            with self.assertRaisesRegex(Exception,'not cached'):
                generate(request)


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','requires native display or Xvfb')
class UiTests(unittest.TestCase):
    def test_entries_and_validation_run_in_native_window(self):
        root=tk.Tk()
        try:
            studio=RaidStudio(root)
            root.update()
            self.assertTrue(root.winfo_ismapped())
            self.assertEqual(studio.key_entry.cget('show'),'•')
            self.assertIn('Match raids',studio.match_button.cget('text'))
            studio.first_merge.set('AAAAAAAAAAAAAAAA')
            studio.second_merge.set('AAAAAAAAAAAAAAAA')
            studio.match_button.invoke()
            root.update()
            self.assertIn('different report IDs',studio.status.get())
            self.assertEqual(studio.merge_button.cget('state'),'disabled')
            self.assertNotIn('AAAAAAAAAAAAAAAA',studio.key.get())
        finally:
            root.destroy()

if __name__=='__main__':unittest.main()
