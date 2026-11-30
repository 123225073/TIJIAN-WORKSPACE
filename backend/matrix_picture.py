"""Render versioned platform pictures and resolve their saved article assets."""
from __future__ import annotations

import base64
import re
import uuid
from functools import lru_cache
from pathlib import Path
from threading import RLock

import markdown
from bs4 import BeautifulSoup
from fastapi import Depends, Response
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import article_production, store


FONT_PATHS = {
    'regular': ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/simhei.ttf',
                '/System/Library/Fonts/PingFang.ttc',
                '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc'),
    'bold': ('C:/Windows/Fonts/msyhbd.ttc', 'C:/Windows/Fonts/simhei.ttf',
             '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'),
}
PICTURE_RE = re.compile(r'/api/(studio/assets|illustrations)/([a-f0-9]{32}(?:[a-f0-9]{32})?)/file')
SECTION_HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
EMOJI = re.compile(r'([\U0001f000-\U0001faff\u2600-\u27bf]\ufe0f?(?:\u200d[\U0001f000-\U0001faff]\ufe0f?)*)')
CARD_SIZE = (1080, 1440)
CARD_TITLE_TOP = 170
CARD_TITLE_STEP = 82
CARD_BODY_GAP = 46
CARD_BODY_STEP = 74
CARD_BODY_BOTTOM = 1240
MAX_CARDS = 24
CARD_LOCK = RLock()
CARD_PALETTES = (
    ('#f4e7dc', '#3e2b22', '#a94c31'),
    ('#e5eeea', '#18382f', '#30725f'),
    ('#e7ecf5', '#263450', '#48669e'),
)


def _font(size, *, bold=False):
    candidates = FONT_PATHS['bold'] + FONT_PATHS['regular'] if bold else FONT_PATHS['regular']
    for path in candidates:
        try:
            if Path(path).is_file():
                return ImageFont.truetype(path, size)
        except OSError:
            continue
    raise ValueError('设备缺少可用的中文字体，无法生成可读的图片')


@lru_cache(maxsize=16)
def _emoji_font(size):
    for name in ('C:/Windows/Fonts/seguiemj.ttf', '/System/Library/Fonts/Apple Color Emoji.ttc',
                 '/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return None


def _runs(text, font):
    for index, value in enumerate(EMOJI.split(text)):
        if not value:
            continue
        emoji = _emoji_font(round(font.size * .82)) if index % 2 else None
        yield value, emoji or font, bool(emoji)


def _length(draw, text, font):
    return sum(draw.textlength(value, font=face) for value, face, _ in _runs(text, font))


def _text(draw, x, y, text, font, fill, **style):
    for value, face, emoji in _runs(text, font):
        draw.text((x, y), value, font=face, fill=fill, anchor='lt',
                  **({'embedded_color': True} if emoji else style))
        x += draw.textlength(value, font=face)


def _lines(draw, text, font, width):
    # Keep Latin words together when they fit. Break an oversized word or a
    # continuous run of Chinese characters at the pixel boundary.
    for paragraph in text.split('\n'):
        line = ''
        tokens = [piece for value, _, emoji in _runs(paragraph, font)
                  for piece in ([value] if emoji else re.findall(r'[\x21-\x7e]+|.', value))]
        for word in tokens:
            if _length(draw, word, font) > width:
                pieces = word
            else:
                pieces = (word,)
            for part in pieces:
                if line and _length(draw, line + part, font) > width:
                    yield line.rstrip()
                    line = ''
                if line or part.strip():
                    line += part
        yield line.rstrip()


def _save(picture, path, fmt):
    path = Path(path)
    staging = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        options = {'quality': 92} if fmt in {'JPEG', 'WEBP'} else {}
        picture.save(staging, format=fmt, **options)
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def finish_cover(path, title):
    """Place the actual saved Chinese title on an exact 16:9 cover."""
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 160:
        raise ValueError('公众号封面需要 160 字以内的文章标题')
    title = ' '.join(title.split())
    with Image.open(path) as source:
        fmt = source.format
        if fmt not in {'PNG', 'JPEG', 'WEBP'}:
            raise ValueError('公众号封面底图格式不受支持')
        picture = ImageOps.fit(ImageOps.exif_transpose(source).convert('RGB'), (1600, 900),
                               method=Image.Resampling.LANCZOS, centering=(.57, .5))
    screen = Image.new('RGBA', picture.size)
    shade = ImageDraw.Draw(screen)
    for x in range(1600):
        alpha = round(226 * max(0, min(1, (1420 - x) / 880)))
        shade.line((x, 0, x, 899), fill=(10, 26, 34, alpha))
    picture.paste(screen, mask=screen.getchannel('A'))
    draw = ImageDraw.Draw(picture)
    for size in (88, 74, 62, 52, 44, 38):
        font = _font(size, bold=True)
        lines = list(_lines(draw, title, font, 980))
        if len(lines) <= 5:
            break
    spacing = round(size * 1.27)
    top = (900 - len(lines) * spacing) // 2
    draw.rectangle((96, top - 44, 174, top - 33), fill='#a7d1ac')
    for index, line in enumerate(lines):
        _text(draw, 96, top + index * spacing, line, font, '#fffdf4', stroke_width=1, stroke_fill='#1b322e')
    _save(picture, path, fmt)


def _article_html(content):
    body = article_production.reader_production_body(content.get('body') or content.get('text') or '')
    body = re.sub(r'\[(?:资料|来源|系统资料)?\s*[a-f\d]{32}(?:[a-f\d]{32})?\](?!\()', '', body, flags=re.I)
    body = re.sub(r'\{#(?:/?(?:color|size))(?::[a-z0-9]+)?\}', '', body)
    return BeautifulSoup(markdown.markdown(body, extensions=['fenced_code']), 'html.parser')


def _sections(content):
    soup = _article_html(content)
    for item in soup.find_all(['img', 'script', 'style']):
        item.decompose()
    for item in soup.find_all('br'):
        item.replace_with('\n')
    title = str(content.get('title') or '').strip() or '小红书笔记'
    nodes = soup.find_all(SECTION_HEADINGS | {'p', 'ul', 'ol', 'blockquote', 'pre'}, recursive=False)
    def heading(node):
        if node.name in SECTION_HEADINGS:
            return node.get_text().strip()
        strong = node.find('strong', recursive=False) if node.name == 'p' else None
        if strong and strong.get_text().strip() == node.get_text().strip():
            return strong.get_text().strip()
        return ''

    has_sections = any(heading(node) and heading(node) != title for node in nodes)
    next_heading, paragraphs = title, []
    for node in nodes:
        label = heading(node)
        if label:
            if paragraphs:
                yield next_heading, '\n'.join(paragraphs)
                paragraphs = []
            next_heading = label
        elif node.name in {'ul', 'ol'}:
            for index, item in enumerate(node.find_all('li', recursive=False), start=1):
                prefix = f'{index}. ' if node.name == 'ol' else '• '
                paragraphs.append(prefix + item.get_text().strip())
        else:
            value = re.sub(r'\s+', ' ', node.get_text()).strip()
            if not value or value.lstrip().startswith(('#', '话题标签：', '话题：', '标签：')):
                continue
            paragraphs.append(value)
        if not has_sections and paragraphs:
            yield next_heading, '\n'.join(paragraphs)
            paragraphs = []
    if paragraphs:
        yield next_heading, '\n'.join(paragraphs)


def _card_pages(content):
    probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    title_font, body_font = _font(66, bold=True), _font(47)
    pages = []
    for heading, body in _sections(content):
        heading_lines = list(_lines(probe, heading, title_font, 880))
        if len(heading_lines) > 5:
            raise ValueError('小红书的小标题过长，请缩短后再生成卡片')
        lines = list(_lines(probe, body, body_font, 880))
        body_top = CARD_TITLE_TOP + CARD_TITLE_STEP * len(heading_lines) + CARD_BODY_GAP
        max_lines = 1 + (CARD_BODY_BOTTOM - body_top - body_font.size) // CARD_BODY_STEP
        for page in range(0, len(lines), max_lines):
            pages.append((heading, heading_lines, lines[page:page + max_lines]))
            if len(pages) > MAX_CARDS:
                raise ValueError('文稿超过 24 张卡片的可读范围，请精简后再生成')
    if not pages:
        raise ValueError('请先填写并保存小红书文案正文')
    return pages, title_font, body_font


def _render_card(path, heading, body, index, total, fonts):
    base, ink, accent = CARD_PALETTES[index % len(CARD_PALETTES)]
    picture = Image.new('RGB', CARD_SIZE, base)
    draw = ImageDraw.Draw(picture)
    draw.rectangle((94, 96, 184, 108), fill=accent)
    y = CARD_TITLE_TOP
    for line in heading:
        _text(draw, 94, y, line, fonts[0], ink)
        y += CARD_TITLE_STEP
    y += CARD_BODY_GAP
    for line in body:
        _text(draw, 94, y, line, fonts[1], ink)
        y += CARD_BODY_STEP
    draw.line((94, 1290, 986, 1290), fill=accent, width=2)
    draw.text((986, 1342), f'{index + 1:02d} / {total:02d}', font=_font(30),
              fill=accent, anchor='rt')
    _save(picture, path, 'PNG')


def _assets(owner, content, role):
    with store.conn() as connection:
        rows = connection.execute(
            "SELECT * FROM objects WHERE owner=? AND kind='studio_asset' "
            "AND json_extract(data,'$.matrix_picture.content_id')=? "
            "AND json_extract(data,'$.matrix_picture.role')=? ORDER BY updated DESC",
            (owner, content['id'], role),
        ).fetchall()
    return [row for row in map(store.unpack, rows)
            if row.get('status') == 'ready' and not row.get('archived') and not row.get('deleted')]


def wechat_cover(owner, content):
    from . import media_studio

    title = ' '.join(str(content.get('title') or '').split())
    return next((asset['id'] for asset in _assets(owner, content, 'wechat-cover')
                 if ' '.join(str(asset['matrix_picture'].get('title') or '').split()) == title
                 and asset.get('local_file') and media_studio._path(owner, asset['local_file']).is_file()), '')


def xiaohongshu_cards(owner, content):
    from . import media_studio

    current = [asset for asset in _assets(owner, content, 'xiaohongshu-card')
               if asset['matrix_picture']['content_version'] == content['version']
               and asset.get('local_file') and media_studio._path(owner, asset['local_file']).is_file()]
    ordered = sorted(current, key=lambda row: row['matrix_picture']['index'])
    if any((row['matrix_picture']['index'], row['matrix_picture'].get('total')) != (index, len(ordered))
           for index, row in enumerate(ordered)):
        return []
    return ordered


def _public(owner, asset):
    from . import media_studio

    return media_studio._public(asset, owner=owner)


def available(owner, content, channel):
    if channel == 'xiaohongshu':
        return [_public(owner, asset) for asset in xiaohongshu_cards(owner, content)]
    from . import media_studio, wechat_publish

    seen, result = set(), []
    try:
        delivery = wechat_publish._delivery(owner, wechat_publish._matrix_delivery_id(owner, content['flow_id'], content))
    except (store.Missing, ValueError):
        delivery = {}
    cover = delivery.get('cover_asset_id') or wechat_publish._saved_matrix_cover(owner, content)
    sources = [('studio/assets', cover, '公众号封面')] if cover else []
    for tag in _article_html(content).find_all('img'):
        local = PICTURE_RE.fullmatch(tag.get('src', ''))
        if local:
            sources.append((*local.groups(), tag.get('alt') or '公众号正文配图'))
    for kind, ident, label in sources:
        if ident in seen:
            continue
        seen.add(ident)
        try:
            asset = store.get(owner, ident)
        except store.Missing:
            continue
        if asset.get('archived') or asset.get('deleted'):
            continue
        if (kind == 'studio/assets' and asset['kind'] == 'studio_asset' and asset.get('asset_type') == 'image'
                and asset.get('status') == 'ready' and asset.get('local_file')
                and media_studio._path(owner, asset['local_file']).is_file()):
            result.append({**_public(owner, asset), 'title': label})
        elif kind == 'illustrations' and asset['kind'] == 'illustration':
            mime = asset.get('data_uri', '').split(';', 1)[0].removeprefix('data:')
            result.append({'id': ident, 'title': label, 'kind': 'illustration',
                           'mime_type': mime,
                           'file_url': f"/api/studio/matrix-pictures/{content['id']}/illustrations/{ident}"})
    return result


def generate_cards(owner, content):
    from . import media_studio

    pages, *fonts = _card_pages(content)
    items = []
    for index, (heading, heading_lines, text_lines) in enumerate(pages):
        ident = store.digest(f"matrix-card:{owner}:{content['id']}:{content['version']}:{index}")
        path = media_studio._path(owner, ident + '.png')
        try:
            asset = store.get(owner, ident)
        except store.Missing:
            asset = {}
        if (not asset or asset.get('archived') or asset.get('deleted') or not path.is_file()
                or asset.get('matrix_picture', {}).get('total') != len(pages)):
            _render_card(path, heading_lines, text_lines, index, len(pages), fonts)
            asset = store.put(owner, 'studio_asset', {
                **media_studio._metadata(path, '.png'), 'title': heading, 'asset_type': 'image',
                'provider': 'local', 'status': 'ready', 'compat': media_studio.COMPAT['image'],
                'local_file': path.name, 'flow_id': content.get('flow_id', ''),
                'matrix_picture': {'content_id': content['id'], 'content_version': content['version'],
                                   'role': 'xiaohongshu-card', 'index': index, 'total': len(pages)},
            }, ident)
        items.append(_public(owner, asset))
    return items


def register(app, user, error):
    def content(owner, ident):
        row = store.get(owner, ident)
        if (row['kind'] != 'content' or row.get('archived') or row.get('deleted')
                or row.get('creation_channel') not in {'wechat', 'xiaohongshu'}
                or not row.get('flow_id')):
            error(404, '矩阵稿件不可用')
        return row

    @app.get('/api/studio/matrix-pictures/{ident}')
    def pictures(ident: str, u=Depends(user)):
        row = content(u['id'], ident)
        return {'items': available(u['id'], row, row['creation_channel']), 'content_version': row['version']}

    @app.get('/api/studio/matrix-pictures/{ident}/illustrations/{asset_id}')
    def illustration(ident: str, asset_id: str, u=Depends(user)):
        owner = u['id']
        row = content(owner, ident)
        if row['creation_channel'] != 'wechat' or not any(
            asset['id'] == asset_id and asset.get('kind') == 'illustration'
            for asset in available(owner, row, 'wechat')
        ):
            error(404, '公众号正文中没有可用的这张图片')
        asset = store.get(owner, asset_id)
        uri = re.fullmatch(r'data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)', asset.get('data_uri', ''))
        if not uri:
            error(404, '正文配图文件不可用')
        return Response(base64.b64decode(uri[2], validate=True), media_type=uri[1])

    @app.post('/api/studio/matrix-pictures/{ident}/cards')
    def cards(ident: str, data: dict, u=Depends(user)):
        owner = u['id']
        # The same version reuses finished files, including a partial attempt.
        with CARD_LOCK:
            row = content(owner, ident)
            if row['creation_channel'] != 'xiaohongshu':
                error(400, '请在小红书文稿下生成文字卡片')
            if set(data) != {'version'} or type(data['version']) is not int or data['version'] != row['version']:
                error(409, '文稿已修改，请刷新后为已保存的版本生成卡片')
            return {'items': generate_cards(owner, row), 'content_version': row['version']}
