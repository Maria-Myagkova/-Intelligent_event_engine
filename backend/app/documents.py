import hashlib
import re
import json
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from docx import Document as WordDocument
from pypdf import PdfReader
from defusedxml.ElementTree import fromstring as safe_xml

MAX_BYTES = 10 * 1024 * 1024
MAX_CHARS = 200000


class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts = []; self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ['script', 'style']:
            self.hidden += 1
        if tag in ['p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3'] and not self.hidden:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ['script', 'style']:
            self.hidden = max(0, self.hidden - 1)
        if tag in ['p', 'div', 'tr', 'li', 'td', 'th'] and not self.hidden:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def normalize(text: str) -> str:
    text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\x00', '')
    return re.sub(r'[ \t\u00a0\u202f]+', ' ', text).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def parse_file(filename: str, content: bytes) -> str:
    if len(content) > MAX_BYTES:
        raise ValueError('Файл больше 10 МБ')
    suffix = Path(filename).suffix.lower()
    if suffix == '.txt':
        text = content.decode('utf-8-sig')
    elif suffix in ['.json', '.xml', '.html', '.htm']:
        text = content.decode('utf-8-sig')
        if suffix == '.json':
            json.loads(text)  # Validate syntax; retain exact text, numbers and keys for evidence.
        elif suffix == '.xml':
            safe_xml(text)  # Reject entities/DTD expansion and external references.
        else:
            parser = HTMLText(); parser.feed(text); parser.close()
            text = ''.join(parser.parts)
    elif suffix == '.docx':
        try:
            with ZipFile(BytesIO(content)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 40 * 1024 * 1024:
                    raise ValueError('Слишком большой распакованный DOCX')
            doc = WordDocument(BytesIO(content))
            # Preserve paragraph/table order, including nested table text.
            from docx.oxml.ns import qn
            paragraphs = doc.element.body.iter(qn('w:p'))
            text = '\n'.join(''.join(t.text or '' for t in p.iter(qn('w:t'))) for p in paragraphs)
        except BadZipFile as exc:
            raise ValueError('Повреждённый DOCX') from exc
    elif suffix == '.pdf':
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise ValueError('Зашифрованный PDF не поддерживается')
        if len(reader.pages) > 100:
            raise ValueError('Максимум 100 страниц PDF')
        parts = []
        for page in reader.pages:
            parts.append(page.extract_text() or '')
            if sum(map(len, parts)) > MAX_CHARS:
                raise ValueError('Документ длиннее 200 000 символов')
        text = '\n'.join(parts)
    else:
        raise ValueError('Поддерживаются TXT, DOCX, текстовый PDF, HTML, JSON, XML (UTF-8)')
    text = normalize(text)
    if len(text) < 20:
        raise ValueError('Мало текста. Для сканов сначала нужен OCR')
    if len(text) > MAX_CHARS:
        raise ValueError('Документ длиннее 200 000 символов')
    return text


def chunks(text: str, size: int = 4000, overlap: int = 400):
    if not 0 <= overlap < size:
        raise ValueError('Invalid chunk bounds')
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            earliest = start + max(size * 3 // 4, overlap + 1)
            if earliest < end:
                boundary = list(re.finditer(r'\n|[.!?]\s+', text[earliest:end]))
                if boundary:
                    end = earliest + boundary[-1].end()
        yield start, text[start:end]
        if end == len(text):
            break
        start = end - overlap
