"""Type, size and metadata of the images of formatted text (#1372), in pure Python."""

import io
import struct
import zlib

import pytest

from skeleton.files.image_metadata import ImageRejected, inspect, sniff, strip_metadata

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

GPS = 0x8825


def _jpeg_with_exif(size=(40, 30), orientation=6):
    image = Image.new("RGB", size, (200, 30, 30))
    exif = Image.Exif()
    exif[0x010F] = "CameraDeTeste"  # Make
    exif[0x0112] = orientation
    exif[GPS] = {1: "S", 2: (23.0, 33.0, 1.0), 3: "W", 4: (46.0, 38.0, 1.0)}
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif.tobytes(), comment=b"comentario secreto", quality=80)
    return buffer.getvalue()


def _png_with_text(size=(12, 9), mode="RGBA"):
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Author", "Pessoa")
    info.add_itxt("XML:com.adobe.xmp", "<x:xmpmeta>gps</x:xmpmeta>")
    buffer = io.BytesIO()
    Image.new(mode, size, (0, 0, 255, 128)).save(buffer, "PNG", pnginfo=info)
    return buffer.getvalue()


def _webp_with_exif(size=(20, 10)):
    exif = Image.Exif()
    exif[0x010F] = "CameraDeTeste"
    exif[GPS] = {1: "S", 2: (1.0, 2.0, 3.0)}
    buffer = io.BytesIO()
    Image.new("RGBA", size, (10, 200, 10, 255)).save(buffer, "WEBP", exif=exif.tobytes(), xmp=b"<xmp>gps</xmp>")
    return buffer.getvalue()


def test_jpeg_loses_gps_comment_and_camera_but_keeps_orientation():
    original = _jpeg_with_exif()
    assert b"secreto" in original and b"CameraDeTeste" in original
    stripped, info = strip_metadata(original)
    assert info.content_type == "image/jpeg"
    assert (info.width, info.height, info.orientation) == (30, 40, 6)  # As shown: rotated.
    assert b"secreto" not in stripped
    assert b"CameraDeTeste" not in stripped
    with Image.open(io.BytesIO(stripped)) as image:
        image.load()
        exif = image.getexif()
        assert dict(exif) == {0x0112: 6}
        assert GPS not in exif
        assert image.size == (40, 30)
    assert inspect(stripped) == info


def test_jpeg_without_orientation_gets_no_exif():
    stripped, info = strip_metadata(_jpeg_with_exif(orientation=1))
    assert (info.width, info.height) == (40, 30)
    assert b"Exif" not in stripped


def test_progressive_jpeg_keeps_every_scan():
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (1, 2, 3)).save(buffer, "JPEG", progressive=True, comment=b"x-comentario")
    stripped, info = strip_metadata(buffer.getvalue())
    assert (info.width, info.height) == (64, 48)
    assert b"x-comentario" not in stripped
    with Image.open(io.BytesIO(stripped)) as image:
        image.load()


def test_jpeg_drops_what_follows_the_end():
    stripped, _ = strip_metadata(_jpeg_with_exif() + b"\xff\xd8 segunda imagem com GPS")
    assert stripped.endswith(b"\xff\xd9")
    assert b"segunda" not in stripped


def test_png_loses_text_and_xmp_and_keeps_transparency():
    original = _png_with_text()
    stripped, info = strip_metadata(original)
    assert (info.content_type, info.width, info.height) == ("image/png", 12, 9)
    assert b"Pessoa" not in stripped and b"xmpmeta" not in stripped
    with Image.open(io.BytesIO(stripped)) as image:
        image.load()
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0)) == (0, 0, 255, 128)
        assert not image.text


def test_webp_loses_exif_and_xmp():
    original = _webp_with_exif()
    assert b"xmp" in original
    stripped, info = strip_metadata(original)
    assert (info.content_type, info.width, info.height) == ("image/webp", 20, 10)
    assert b"EXIF" not in stripped and b"XMP " not in stripped and b"gps" not in stripped
    with Image.open(io.BytesIO(stripped)) as image:
        image.load()
        assert image.size == (20, 10)
        assert not image.getexif()


@pytest.mark.parametrize("lossless", [True, False])
def test_simple_webp_sizes(lossless):
    buffer = io.BytesIO()
    Image.new("RGB", (33, 17), (5, 5, 5)).save(buffer, "WEBP", lossless=lossless)
    info = inspect(buffer.getvalue())
    assert (info.width, info.height) == (33, 17)


def test_gif_size_and_passthrough():
    buffer = io.BytesIO()
    Image.new("P", (7, 5)).save(buffer, "GIF")
    data = buffer.getvalue()
    stripped, info = strip_metadata(data)
    assert stripped == data
    assert (info.content_type, info.width, info.height) == ("image/gif", 7, 5)


def _minimal_png(width, height):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")


def test_a_huge_declared_size_is_read_without_decoding():
    info = inspect(_minimal_png(50_000, 50_000))
    assert info.pixels == 2_500_000_000


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"<!doctype html><html>",
        b"%PDF-1.7",
        b"\x89PNG\r\n\x1a\n",
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00",
        b"\xff\xd8\xff\xe0\x00\x10JFIF",
        b"\xff\xd8\xff\xc0\x00\x11\x08\x00\x10\x00\x10",
        b"RIFF\x04\x00\x00\x00WEBP",
        b"RIFF\xff\xff\x00\x00WEBPVP8 ",
        b"GIF89a\x01",
    ],
)
def test_malformed_and_unknown_are_refused(data):
    with pytest.raises(ImageRejected):
        inspect(data)
    with pytest.raises(ImageRejected):
        strip_metadata(data)


def test_truncated_real_images_are_refused():
    for data in (_jpeg_with_exif(), _png_with_text(), _webp_with_exif()):
        with pytest.raises(ImageRejected):
            strip_metadata(data[: len(data) // 2])


def test_sniff_never_accepts_svg_or_html():
    assert sniff(b"<svg") is None
    assert sniff(b"\x89PNG\r\n\x1a\n") == "image/png"
