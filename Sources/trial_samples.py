# SPDX-License-Identifier: GPL-3.0-only
"""Small in-memory format probes. Only fixed names and content, no user files."""
import base64


# Two synthetic 320 x 208 five-bar raster patterns. No EXIF or embedded previews.
_JPEG = base64.b64decode(
    b"/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAQDAwQDAwQEBAQFBQQFBwsHBwYGBw4KCggLEA4RERAOEA8SFBoWEhMYEw8QFh8X"
    b"GBsbHR0dERYgIh8cIhocHRz/2wBDAQUFBQcGBw0HBw0cEhASHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwc"
    b"HBwcHBwcHBwcHBwcHBz/wAARCADQAUADASIAAhEBAxEB/8QAFgABAQEAAAAAAAAAAAAAAAAAAAcI/8QAFBABAAAAAAAAAAAA"
    b"AAAAAAAAAP/EABgBAQADAQAAAAAAAAAAAAAAAAAFBggH/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAwDAQACEQMRAD8Ay2As"
    b"aEAAAAAAWwBMOXgAAAAAKkAr6FAAAAAAXYBn5rsAAAAABJQEyvgAAAAADEoDuDOQAAAAAC2AJhy8AAAAABUgFfQoAAAAAC7A"
    b"M/NdgAAAAAJKAmV8AAAAAAYlAdwZyAAAAAAWwBMOXgAAAAAKkAr6FAAAAAAXYBn5rsAAAAABJQEyvgAAAAADEoDuDOQAAAAA"
    b"C2AJhy8AAAAABUgFfQoAAAAAC7AM/NdgAAAAAJKAmV8AAAAAAYlAdwZyAAAAAAWwBMOXgAAAAAKkAr6FAAAAAAXYBn5rsAAA"
    b"AABJQEyvgAAAAADEoDuDOQAAAAAC2AJhy8AAAAABUgFfQoAAAAAC7AM/NdgAAAAAJKAmV8AAAAAAYlAdwZyAAAAAAWwBMOXg"
    b"AAAAAKkAr6FAAAAAAXYBn5rsAAAAABJQEyvgAAAAADEoDuDOQAAAAAC2AJhy8AAAAABUgFfQoAAAAAC7AM/NdgAAAAAJKAmV"
    b"8AAAAAAYlAdwZyAAAAAAWwBMOXgAAAAAKkAr6FAAAAAAXYBn5rsAAAAABJQEyvgAAAAADEoDuDOQAAAAAC2AJhy8AAAAABUg"
    b"FfQoAAAAAC7AM/NdgAAAAAJKAmV8AAAAAAYlAdwZyAAAAAAWwBMOXgAAAAAKkAr6FAAAAAAXYBn5rsAAAAABJQEyvgAAAAAD"
    b"EoDuDOQAAAAAC2AJhy8AAAAABUgFfQoAAAAAC7AM/NdgAAAAAJKAmV8AAAAAAYlAdwZyAAAAAAWwBMOXgAAAAAKkAr6FAAAA"
    b"AAXYBn5rsAAAAABJQEyvgAAAAAD/2Q=="
)
_PNG = base64.b64decode(
    b"iVBORw0KGgoAAAANSUhEUgAAAUAAAADQCAIAAAD54y8KAAAD/klEQVR42u3ToQ2AMAAEwG4IQzXB1bNEJ6hHolkBgUITVIf4"
    b"5JJb4UpberSjXtHu84v27iPas27RisACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyyw"
    b"wAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMAC"
    b"CyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgss"
    b"sMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDA"
    b"AgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAIL"
    b"LLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyyw"
    b"wAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMAC"
    b"CyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgss"
    b"sMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDA"
    b"AgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAIL"
    b"LLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyyw"
    b"wAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMAC"
    b"CyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgss"
    b"sMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCyywwAILLLDAAgsssMACCzz9TgSv0lVeVW8AAAAASUVORK5CYII="
)


def _pdf():
    """A single page with a label. No URLs, actions, attachments or metadata."""
    text = b'BT /F 22 Tf 30 90 Td (anDrop PDF sample) Tj ET'
    objects = (
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 320 208] /Contents 4 0 R '
        b'/Resources << /Font << /F 5 0 R >> >> >>',
        b'<< /Length %d >>\nstream\n%s\nendstream' % (len(text), text),
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    )
    data = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(b'%d 0 obj\n%s\nendobj\n' % (number, obj))
    xref = len(data)
    count = len(objects) + 1
    data.extend(b'xref\n0 %d\n0000000000 65535 f \n' % count)
    for offset in offsets:
        data.extend(b'%010d 00000 n \n' % offset)
    data.extend(b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (count, xref))
    return bytes(data)


_DOCUMENT = ('anDrop.pdf', _pdf())
_PHOTO = ('anDrop.jpg', _JPEG)
_SAMPLES = {
    'text': (('anDropFixture.txt', b'anDropFixture'),),
    'pdf': (_DOCUMENT,),
    'photo': (_PHOTO,),
    'images': (_PHOTO, ('anDrop.png', _PNG)),
    'mixed': (_PHOTO, _DOCUMENT),
    'pdf_first': (_DOCUMENT, _PHOTO),
}


def samples(kind):
    if not isinstance(kind, str) or kind not in _SAMPLES:
        raise ValueError('Unsupported test sample')
    return _SAMPLES[kind]
