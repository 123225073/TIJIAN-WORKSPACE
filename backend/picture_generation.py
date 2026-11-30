"""Reference intent and deterministic finishing for the image workbench."""

from collections import Counter
from pathlib import Path
import re

from PIL import Image, ImageOps

from .image_parameters import delivery_size, framing_instruction


ROLES = {'auto', 'style', 'subject', 'layout', 'logo'}
POSITIONS = {
    'top_left': '左上角', 'top_right': '右上角', 'bottom_left': '左下角',
    'bottom_right': '右下角', 'bottom_center': '正下方', 'top_center': '正上方',
}
_POSITION_HINTS = {
    '左上': 'top_left', '右上': 'top_right', '左下': 'bottom_left', '右下': 'bottom_right',
    '正下': 'bottom_center', '底部居中': 'bottom_center', '正上': 'top_center', '顶部居中': 'top_center',
}
_NUMBERED_IMAGE = re.compile(r'(?:参考(?:图片|图像|图)?|图片|图像|图|@image|\b(?:reference|ref)\s+image)\s*[#＃]?\s*(\d{1,2})(?!\d)', re.I)
_LOGO = re.compile(r'(?<![a-z])logo\b|标志|标识|商标|徽标', re.I)
_RELATION = re.compile(r'^\s*(?:(?:的|中|里的)\s*)?(?:是|为|用作|用于|作为|只参考|仅参考|提供|拿来|展示|保留|提取|参考|里的?|中的?|[:：])?')
_STYLE = re.compile(r'风格|配色|色调|笔触|质感|光影|style|palette', re.I)
_LAYOUT = re.compile(r'构图|布局|排版|版式|composition|layout', re.I)
_SUBJECT = re.compile(r'厂址|工厂|厂房|楼栋|建筑|主体|产品|人物|电梯|外观|subject|product|building', re.I)
_KEEP_SUBJECT = re.compile(
    r'(?:^|[，,。；;\n])\s*(?:请)?(?:保留|保持|沿用)(?:(?:原图|参考图|原有)的?)?(?:主体|产品|人物|电梯外观)'
    r'|(?:^|[,.;\n])\s*(?:please\s+)?(?:keep|retain|preserve)\s+(?:the\s+)?(?:(?:original|existing|reference)\s+)?(?:subject|product|person|elevator)\b',
    re.I,
)
_LOGO_ROLE = re.compile(r'^(?:(?:这个|该|我们|我的|公司的|的|品牌|公司|产品|透明(?:背景|底)?|原版|原始|真实|电梯|素材|图中|这张)\s*)*(?:logo\b|标志|标识|商标|徽标)', re.I)


def reference_ids(inputs):
    return inputs.get('image_ids') or ([inputs['image_id']] if inputs.get('image_id') else [])


def reference_plan(inputs):
    """Explicit roles win. Recognize numbered natural-language assignments on existing drafts."""
    prompt = inputs.get('prompt', '')
    roles = inputs.get('image_reference_roles') or {}
    plans = []
    inferred = {}
    position = None
    for match in _NUMBERED_IMAGE.finditer(prompt):
        number = int(match[1])
        clause = re.split(r'[，,。；;\n]', prompt[match.end():], maxsplit=1)[0][:80]
        detail = _RELATION.sub('', clause, count=1)
        if _LOGO_ROLE.match(detail):
            inferred[number] = 'logo'
        elif _STYLE.search(detail):
            inferred.setdefault(number, 'style')
        elif _LAYOUT.search(detail):
            inferred.setdefault(number, 'layout')
        elif _SUBJECT.search(detail):
            inferred.setdefault(number, 'subject')
    if not inferred and _KEEP_SUBJECT.search(prompt):
        inferred[1] = 'subject'
    explicit_logo = any(role == 'logo' for role in roles.values())
    for number, identifier in enumerate(reference_ids(inputs), 1):
        role = roles.get(identifier, 'auto')
        if role == 'auto':
            role = inferred.get(number, 'style')
            if role == 'logo' and explicit_logo:
                role = 'style'
        plans.append((number, identifier, role))
    if any(role == 'logo' for _, _, role in plans):
        position = inputs.get('image_logo_position')
        if not position:
            for logo in _LOGO.finditer(prompt):
                nearby = re.split(r'[。；;\n]', prompt[logo.end():logo.end()+40], maxsplit=1)[0]
                location = next((value for label, value in _POSITION_HINTS.items() if label in nearby), None)
                if location:
                    position = location
                    break
        position = position or 'top_left'
    return plans, position


def provider_reference_ids(inputs):
    return [asset_id for _, asset_id, role in reference_plan(inputs)[0] if role != 'logo']


def provider_prompt(inputs, options, *, references=False):
    parts = [inputs['prompt']]
    if geometry := framing_instruction(options):
        parts.append(geometry)
    if references:
        plans, position = reference_plan(inputs)
        descriptions = {
            'style': '只借鉴配色、光线、笔触或材质等风格特征；画面主体依据创作要求重新制作，避免复刻该图的主体、文字、品牌和整张版面。',
            'subject': '用于理解用户指定的主体、建筑、产品或外观；位置按本次创作要求安排。',
            'layout': '用于参考构图和排版关系；用本次创作要求中的主体与文字。',
        }
        transfer = 0
        for original, _, role in plans:
            if role == 'logo':
                parts.append(f'原始编号参考图片{original}是本地叠加的品牌标志，未随请求上传。请在{POSITIONS[position]}留出清晰背景，不绘制仿制标志、白底色块或标志占位框。')
            else:
                transfer += 1
                parts.append(f'随请求附带的第{transfer}张是原始编号参考图片{original}：{descriptions[role]}')
    return '\n\n'.join(parts)


def finish_image(source: Path, target: Path, options, logo_path=None, logo_position=None):
    """Save a fitted canvas and composite the real logo with its alpha. Keep provider bytes intact."""
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened)
        original_size = image.size
        target_size = delivery_size(options, image.size)
        needs_fit = bool(target_size and (image.size != target_size or opened.getexif().get(274, 1) != 1))
        if not needs_fit and not logo_path:
            return original_size, False
        icc = opened.info.get('icc_profile')
        alpha_channel = 'A' in image.getbands() or 'transparency' in image.info
        image = image.convert('RGBA')
        if needs_fit:
            image = ImageOps.contain(image, target_size, method=Image.Resampling.LANCZOS)
            edge_colors = [image.getpixel((x, y)) for x in (0, image.width - 1) for y in (0, image.height - 1)]
            background = (0, 0, 0, 0) if alpha_channel and any(color[3] < 255 for color in edge_colors) else Counter(edge_colors).most_common(1)[0][0]
            canvas = Image.new('RGBA', target_size, background)
            canvas.alpha_composite(image, ((canvas.width - image.width)//2, (canvas.height - image.height)//2))
            image = canvas
        if logo_path:
            with Image.open(logo_path) as logo_image:
                logo = ImageOps.exif_transpose(logo_image).convert('RGBA')
            if logo_bounds := logo.getchannel('A').getbbox():
                logo = logo.crop(logo_bounds)
            else:
                raise ValueError('标志图片完全透明，请选择可见的品牌标志')
            margin = max(1, round(min(image.size)*.04))
            box = (max(1, round(image.width*.19)), max(1, round(image.height*.13)))
            logo.thumbnail(box, Image.Resampling.LANCZOS)
            vertical, horizontal = logo_position.split('_')
            x = margin if horizontal == 'left' else image.width - logo.width - margin if horizontal == 'right' else (image.width - logo.width)//2
            y = margin if vertical == 'top' else image.height - logo.height - margin
            image.alpha_composite(logo, (max(0, x), max(0, y)))
        if opened.format == 'JPEG':
            image = image.convert('RGB')
        image.save(target, format=opened.format, icc_profile=icc,
                   **({'quality': 95, 'subsampling': 0} if opened.format == 'JPEG' else {'lossless': True} if opened.format == 'WEBP' else {}))
    return original_size, needs_fit
