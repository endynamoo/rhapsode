"""What a hostile EPUB can and cannot do through the reader's own server.

An EPUB is a zip of markup the reader did not write. The chapter route already strips
it; these guard the other ways in: the raw asset route (which served the book's own
.xhtml as a live page on the app's origin), members that expand to gigabytes, and a
`</STYLE` that ends the sanitised style block early.
"""
from __future__ import annotations

import io
import unittest
import zipfile
from unittest import mock

from fastapi.testclient import TestClient

from murmur import extract, server
from test_import_flow import temp_home


def hostile_epub(extra: dict[str, bytes] | None = None, chapter_style: str = "") -> bytes:
    container = (
        '<?xml version="1.0"?><container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )
    package = (
        '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:identifier id="id">urn:uuid:hostile</dc:identifier>'
        "<dc:title>Hostile Book</dc:title><dc:language>en</dc:language></metadata>"
        '<manifest><item id="ch1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>'
        "</manifest><spine><itemref idref=\"ch1\"/></spine></package>"
    )
    chapter = (
        '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head>'
        f"<title>One</title><style>{chapter_style}</style></head><body>"
        "<p>The first sentence of the chapter. A second sentence follows it.</p>"
        '<p><a href="x.xhtml">more</a></p></body></html>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("OEBPS/content.opf", package)
        archive.writestr("OEBPS/chapter1.xhtml", chapter)
        archive.writestr(
            "OEBPS/x.xhtml",
            "<html><body><script>fetch('/api/docs')</script></body></html>",
        )
        archive.writestr("OEBPS/cover.png", b"\x89PNG\r\n\x1a\nnot-really")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def upload(client: TestClient, data: bytes):
    return client.post(
        "/api/docs/upload", files={"file": ("book.epub", data, "application/epub+zip")}
    )


class EpubAssetTests(unittest.TestCase):
    def test_markup_in_the_book_is_never_served_as_a_page(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            doc = upload(client, hostile_epub()).json()
            response = client.get(f"/api/docs/{doc['id']}/epub/OEBPS/x.xhtml")
            self.assertEqual(200, response.status_code)
            self.assertTrue(response.headers["content-type"].startswith("text/plain"))
            csp = response.headers.get("content-security-policy", "")
            self.assertIn("sandbox", csp)
            self.assertIn("default-src 'none'", csp)

    def test_images_keep_their_type_and_get_the_policy_too(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            doc = upload(client, hostile_epub()).json()
            response = client.get(f"/api/docs/{doc['id']}/epub/OEBPS/cover.png")
            self.assertEqual(200, response.status_code)
            self.assertEqual("image/png", response.headers["content-type"])
            self.assertIn("sandbox", response.headers.get("content-security-policy", ""))

    def test_traversal_and_missing_members_are_404_not_500(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            doc = upload(client, hostile_epub()).json()
            for asset in ("../murmur.db", "OEBPS/../../x", "OEBPS/missing.png"):
                with self.subTest(asset=asset):
                    response = client.get(f"/api/docs/{doc['id']}/epub/{asset}")
                    self.assertEqual(404, response.status_code)

    def test_a_member_too_large_to_hold_is_413(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            doc = upload(client, hostile_epub({"OEBPS/big.bin": b"\0" * 4096})).json()
            with mock.patch.object(extract, "EPUB_MEMBER_LIMIT", 1024):
                response = client.get(f"/api/docs/{doc['id']}/epub/OEBPS/big.bin")
            self.assertEqual(413, response.status_code)
            self.assertIn("MB", response.json()["detail"])


class EpubBombTests(unittest.TestCase):
    def test_an_epub_that_expands_too_far_is_refused_with_a_reason(self) -> None:
        data = hostile_epub({"OEBPS/zeros.bin": b"\0" * (2 * 1024 * 1024)})
        with temp_home():
            client = TestClient(server.app)
            with mock.patch.object(extract, "EPUB_TOTAL_LIMIT", 1024 * 1024):
                response = upload(client, data)
        self.assertEqual(400, response.status_code, response.text[:300])
        self.assertIn("expands", response.json()["detail"])

    def test_a_header_that_understates_the_size_fails_closed(self) -> None:
        # zipfile stops at the declared size and fails the CRC, so a lie in the header
        # cannot turn the size check into an unbounded read.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("a.bin", b"x" * 5000)
        with zipfile.ZipFile(buffer) as archive:
            archive.getinfo("a.bin").file_size = 10  # a header that understates
            with self.assertRaises((extract.MemberTooLarge, zipfile.BadZipFile)):
                extract.read_member(archive, "a.bin", limit=100)


class ChapterStyleTests(unittest.TestCase):
    def test_an_uppercase_style_close_cannot_end_the_block(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            doc = upload(
                client, hostile_epub(chapter_style="p{color:red}</STYLE><img src=x>")
            ).json()
            response = client.get(f"/api/docs/{doc['id']}/chapter/0")
            self.assertEqual(200, response.status_code)
            lowered = response.text.lower()
            # Every style block the route opens is closed by the route, and nothing the
            # book wrote closes one early.
            self.assertEqual(lowered.count("<style>"), lowered.count("</style>"))
            self.assertIn("default-src 'none'", response.headers.get("content-security-policy", ""))


if __name__ == "__main__":
    unittest.main()
