import tempfile
import unittest
from pathlib import Path

from app.files_tool import FileError, Outbox, make_file


class MakeFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def made(self, kind, path, title="", text=""):
        make_file(self.root, kind, path, title, text)
        files = list(self.root.iterdir())
        self.assertEqual(len(files), 1, f"expected one file, got {files}")
        return files[0]

    def test_pdf_is_a_real_pdf(self):
        target = self.made("pdf", "report", "تقرير", "سطر أول\nسطر تاني")
        data = target.read_bytes()
        self.assertTrue(data.startswith(b"%PDF"), "not a PDF header")
        self.assertGreater(len(data), 500)
        self.assertTrue(target.name.endswith(".pdf"))

    def test_docx_is_a_zip_with_the_right_parts(self):
        target = self.made("docx", "cv", "السيرة", "خبرة\nتعليم")
        data = target.read_bytes()
        self.assertTrue(data.startswith(b"PK\x03\x04"), "not a zip header")
        import zipfile

        with zipfile.ZipFile(target) as z:
            names = z.namelist()
        self.assertIn("word/document.xml", names)

    def test_xlsx_stores_numbers_as_numbers(self):
        target = self.made("xlsx", "sheet", "Data", "name,amount\nbread,12\nmilk,7.5")
        import openpyxl

        book = openpyxl.load_workbook(target)
        sheet = book.active
        self.assertEqual(sheet["A1"].value, "name")
        self.assertEqual(sheet["B2"].value, 12)
        self.assertEqual(sheet["B3"].value, 7.5)

    def test_pptx_has_a_slide_per_heading(self):
        target = self.made("pptx", "deck", "خطة", "# أول\n- نقطة\n# تاني\n- نقطة")
        from pptx import Presentation

        deck = Presentation(str(target))
        self.assertGreaterEqual(len(deck.slides), 2)

    def test_csv_round_trips_arabic(self):
        target = self.made("csv", "rows", "", "الاسم,المبلغ\nمحمد,10")
        text = target.read_text(encoding="utf-8-sig")
        self.assertIn("محمد", text)

    def test_png_is_a_png(self):
        target = self.made("png", "image", "عنوان", "سطر")
        data = target.read_bytes()
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_unknown_kind_is_refused(self):
        with self.assertRaises(FileError):
            make_file(self.root, "exe", "bad", "", "")

    def test_name_is_sanitised_and_keeps_the_extension(self):
        target = self.made("csv", "../../etc/pass wd", "", "a,b")
        self.assertEqual(target.parent, self.root)
        self.assertNotIn("..", target.name)


class FakeReply:
    status_code = 200
    text = ""


class OutboxTest(unittest.TestCase):
    def setUp(self):
        import app.files_tool as mod

        self.mod = mod
        self.calls = []
        self.real = mod.requests

        class FakeRequests:
            @staticmethod
            def post(url, data=None, files=None, timeout=None):
                self.calls.append({"url": url, "data": data, "files": files, "timeout": timeout})
                return FakeReply()

        mod.requests = FakeRequests()
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "report.pdf"
        self.file.write_bytes(b"%PDF-1.4 test")

    def tearDown(self):
        self.mod.requests = self.real
        self.tmp.cleanup()

    def test_unbound_outbox_says_so(self):
        with self.assertRaises(FileError) as ctx:
            Outbox().send(str(self.file))
        self.assertIn("no chat", str(ctx.exception))

    def test_pdf_goes_as_a_document(self):
        box = Outbox()
        box.bind("token123", 42)
        out = box.send(str(self.file), "تقرير")
        self.assertIn("sent report.pdf", out)
        call = self.calls[0]
        self.assertIn("/bottoken123/sendDocument", call["url"])
        self.assertEqual(call["data"]["chat_id"], "42")
        self.assertEqual(call["data"]["caption"], "تقرير")
        self.assertIn("document", call["files"])

    def test_png_goes_as_a_photo(self):
        png = Path(self.tmp.name) / "chart.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 40)
        box = Outbox()
        box.bind("t", 7)
        box.send(str(png))
        self.assertIn("/sendPhoto", self.calls[0]["url"])

    def test_missing_file_is_refused(self):
        box = Outbox()
        box.bind("t", 7)
        with self.assertRaises(FileError):
            box.send(str(Path(self.tmp.name) / "nope.pdf"))


if __name__ == "__main__":
    unittest.main()
