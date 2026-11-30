import base64
import io

import pytest
from PIL import Image, ImageChops

from backend import matrix_picture, matrix_publish, media_studio, store
from test_matrix_publication import prepared, preview
from test_workflows import account, client


def png(size):
    image = io.BytesIO()
    Image.new('RGB', size, '#c9d3df').save(image, 'PNG')
    return image.getvalue()


def check_font():
    try:
        matrix_picture._font(42)
    except ValueError:
        pytest.skip('需要系统中文字体')


@pytest.mark.parametrize(('role','index','allowed'), [
    ('wechat-cover', 0, True),
    ('wechat-cover', 1, False),
    ('wechat-cover', False, False),
    ('wechat-cover', 0.0, False),
    ('wechat-illustration', 0, False),
    ('wechat-illustration', 1, True),
    ('wechat-illustration', 2, True),
    ('wechat-illustration', 3, True),
    ('wechat-illustration', 4, False),
])
def test_matrix_picture_draft_accepts_cover_slot_zero(client, monkeypatch, role, index, allowed):
    owner, flow, items, _ = prepared(client, monkeypatch, ('wechat',))
    content = store.get(owner, items[0]['content_id'])
    inputs = {'prompt': '为电梯报价文章准备配图', 'matrix_picture': {
        'content_id': content['id'], 'content_version': content['version'], 'role': role, 'index': index,
    }}
    if role == 'wechat-cover':
        inputs['matrix_wechat_cover'] = {'title': content['title']}
    response = client.post(f"/api/studio/flows/{flow['id']}/drafts", json={'tool': 'text_image', 'input': inputs})
    assert response.status_code == (200 if allowed else 400), response.text
    if allowed:
        assert response.json()['input']['matrix_picture']['index'] == index
    else:
        assert response.json()['detail'] == '公众号图片关联无效'


def test_archived_wechat_cover_is_wide_titled_and_available_for_download_and_publish(client, monkeypatch):
    check_font()
    owner, flow, items, _ = prepared(client, monkeypatch, ('wechat',))
    content = store.get(owner, items[0]['content_id'])
    data_uri = 'data:image/png;base64,' + base64.b64encode(png((640, 640))).decode()
    run = store.put(owner, 'studio_run', {
        'provider': 'images', 'tool': 'text_image', 'model_id': 'fixture',
        'title': '横版封面', 'status': 'archive_failed',
        'result': {'data_uri': data_uri},
        'snapshot': {'input': {
            'prompt': '隔离的本地底图',
            'matrix_picture': {'content_id': content['id'], 'content_version': content['version'],
                               'role': 'wechat-cover', 'index': 0},
            'matrix_wechat_cover': {'title': content['title']},
        }, 'options': {}},
    })
    archived = media_studio._archive(owner, run)
    assert archived['status'] == 'succeeded'
    cover, = archived['asset_ids']
    result = client.get(f'/api/studio/assets/{cover}/file')
    assert result.status_code == 200, result.text[:150] if not result.is_success else ''
    image = Image.open(io.BytesIO(result.content))
    assert image.size == (1600, 900)
    # The isolated flat background cannot produce the light title ink.
    assert image.crop((96, 320, 1076, 600)).getextrema()[0][1] >= 252
    assert matrix_picture.wechat_cover(owner, content) == cover
    listing = '/api/studio/matrix-pictures/' + content['id']
    images = client.get(listing).json()['items']
    assert [asset['id'] for asset in images] == [cover]

    upload = client.post('/api/content/' + content['id'] + '/illustrations/upload',
                         files={'file': ('inline.png', png((300, 200)), 'image/png')}).json()
    inline = upload['illustration_id']
    updated = store.put(owner, 'content', {**content, 'body': content['body'] + f'\n\n![服务范围](/api/illustrations/{inline}/file)'},
                        content['id'], expected=content['version'])
    images = client.get(listing).json()['items']
    assert [asset['id'] for asset in images] == [cover, inline]
    assert client.get(images[1]['file_url']).content.startswith(b'\x89PNG')
    matrix_handoff = client.get(f"/api/wechat-publish/matrix/{flow['id']}/{content['id']}").json()
    assert matrix_handoff['cover_asset_id'] == cover
    assert preview(client, flow, [{**items[0], 'content_version': updated['version']}])[0]['cover_asset_id'] == cover
    assert matrix_picture.wechat_cover(owner, {**updated, 'title': '标题已变更'}) == ''


def test_xiaohongshu_cards_keep_saved_section_text_and_publish_attachments_version_bound(client, monkeypatch):
    check_font()
    owner, flow, items, _ = prepared(client, monkeypatch, ('xiaohongshu',))
    content = store.get(owner, items[0]['content_id'])
    body = '## 报价范围\n\n🔍 先核对安装和运输。\n\n## 保修责任\n\n✅ 写明运行后由谁处理故障。'
    content = store.put(owner, 'content', {**content, 'body': body}, content['id'], expected=content['version'])
    endpoint = '/api/studio/matrix-pictures/' + content['id']
    assert client.post(endpoint + '/cards', json={'version': content['version'] - 1}).status_code == 409
    with pytest.raises(ValueError, match='文字卡片'):
        matrix_publish.package_content(owner, flow, content)
    generated = client.post(endpoint + '/cards', json={'version': content['version']})
    assert generated.status_code == 200, generated.text
    result = generated.json()
    assert [asset['title'] for asset in result['items']] == ['报价范围', '保修责任']
    assert result == client.post(endpoint + '/cards', json={'version': content['version']}).json()
    assert result == client.get(endpoint).json()
    pictures = [Image.open(io.BytesIO(client.get(asset['file_url']).content)).convert('RGB') for asset in result['items']]
    assert all(image.size == matrix_picture.CARD_SIZE for image in pictures)
    assert ImageChops.difference(*pictures).getbbox()
    packet = matrix_publish.package_content(owner, flow, content)
    assert [asset['id'] for asset in packet['attachments']] == [asset['id'] for asset in result['items']]
    assert '先核对安装和运输' in packet['body'] and '<img' not in packet['html']
    newer = store.put(owner, 'content', {**content, 'body': '短段落换成新内容。'}, content['id'], expected=content['version'])
    assert client.get(endpoint).json() == {'items': [], 'content_version': newer['version']}
    assert store.get(owner, content['id'])['body'] == newer['body']
    account(client, 'foreign-cards@example.test')
    assert client.get(endpoint).status_code == 404
    assert client.get(result['items'][0]['file_url']).status_code == 404


def test_long_xiaohongshu_sections_continue_on_next_card_before_footer(tmp_path):
    check_font()
    text = '\n\n'.join('确认井道空间、安全门及日常维保范围。' for _ in range(30))
    pages, *fonts = matrix_picture._card_pages({'title': '井道核对', 'body': '## 现场记录\n\n' + text})
    assert len(pages) >= 2
    path = tmp_path / 'card.png'
    for index, (_, title, lines) in enumerate(pages):
        matrix_picture._render_card(path, title, lines, index, len(pages), fonts)
        image = Image.open(path).convert('RGB')
        blank_area = image.crop((90, 1240, 992, 1288))
        assert ImageChops.difference(blank_area, Image.new('RGB', blank_area.size, image.getpixel((0, 0)))).getbbox() is None
