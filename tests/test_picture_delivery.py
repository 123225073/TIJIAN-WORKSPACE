"""Check the generated downloads and provider-facing contracts with offline fixtures."""

import io

from PIL import Image

from backend import media_registry, media_studio as m
from test_media_studio import asset, studio, submit


def picture_bytes(image):
    buffer = io.BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


def logo_asset(studio):
    logo = Image.new('RGBA', (12, 12))
    logo.paste((255, 0, 0, 128), (2, 2, 7, 7))
    logo.putpixel((10, 10), (255, 255, 0, 255))
    result = studio.post('/api/studio/upload', files={'file': ('brand.png', picture_bytes(logo), 'image/png')})
    assert result.status_code == 200, result.text
    return result.json()


def offline_generation(monkeypatch, sizes):
    requests, uploads = [], []
    media_registry.save_provider({'id': 'wavespeed', 'api_key': 'offline-only'})

    def request(method, url, **kwargs):
        if method == 'POST':
            requests.append((url, kwargs['payload']))
            return {'code': 200, 'data': {'id': f'prediction-{len(requests)}', 'status': 'created'}}
        index = int(url.split('/predictions/')[1].split('/')[0].rsplit('-', 1)[1]) - 1
        return {'code': 200, 'data': {'status': 'completed', 'outputs': [f'https://example.invalid/image-{index}']}}

    def download(owner, asset_id, url, kind):
        path = m._path(owner, asset_id + '.png')
        path.write_bytes(picture_bytes(Image.new('RGB', sizes[int(url.rsplit('-', 1)[1])], (0, 0, 200))))
        return path.name, m._metadata(path, '.png')

    def upload(owner, asset_id, kind, tool, service):
        uploads.append(asset_id)
        return 'https://example.invalid/' + asset_id

    monkeypatch.setattr(m, '_request', request)
    monkeypatch.setattr(m, '_download', download)
    monkeypatch.setattr(m, '_wavespeed_upload', upload)
    return requests, uploads


def test_exact_portrait_download_and_original_logo_in_every_batch_image(studio, monkeypatch):
    requests, uploads = offline_generation(monkeypatch, [(1199, 1312), (2012, 782)])
    logo = logo_asset(studio)
    style, factory = [asset(studio)['id'] for _ in range(2)]
    prompt = '为别墅电梯品牌制作小雪节气海报，参考图片2是我想要的风格，参考图片1是这个品牌的标志，放在画面的左上角，参考图片3是这个品牌的厂址，放在画面的正下方。'
    body = {'tool': 'text_image', 'title': '小雪', 'model_id': 'media:wavespeed-gpt-image-25-flare-edit',
            'input': {'prompt': prompt, 'image_ids': [logo['id'], style, factory]},
            'options': {'requested_size': '720x1280', 'n': 2}}
    saved = studio.post('/api/studio/drafts', json=body)
    assert saved.status_code == 200, saved.text
    run = submit(studio, saved.json()).json()
    result = studio.post('/api/studio/runs/' + run['id'] + '/refresh').json()
    assert result['status'] == 'succeeded', result
    assert len(result['asset_ids']) == len(requests) == 2
    assert uploads == [style, factory]
    for _, payload in requests:
        assert payload['aspect_ratio'] == '9:16' and payload['resolution'] == '1k'
        assert 'requested_size' not in payload
        assert '720 × 1280' in payload['prompt'] and '竖版 9:16' in payload['prompt']
        assert '第1张是原始编号参考图片2：只借鉴' in payload['prompt']
        assert '第2张是原始编号参考图片3：用于理解' in payload['prompt']
        assert '请在左上角留出' in payload['prompt']
    for identifier, source_size in zip(result['asset_ids'], [(1199, 1312), (2012, 782)]):
        record = next(a for a in studio.get('/api/studio/assets').json()['items'] if a['id'] == identifier)
        assert (record['width'], record['height']) == (720, 1280)
        assert record['logo_asset_id'] == logo['id']
        assert record['delivery_fitted']
        download = studio.get(record['file_url'])
        assert download.status_code == 200
        image = Image.open(io.BytesIO(download.content))
        assert image.size == (720, 1280)
        assert image.getpixel((29, 29))[:3] == (128, 0, 100)
        assert image.getpixel((36, 29))[:3] == (0, 0, 200)  # Transparent part of original logo.
        source = studio.get(record['original_file_url'])
        assert source.status_code == 200
        assert Image.open(io.BytesIO(source.content)).size == source_size


def test_explicit_logo_only_never_sent_to_provider(studio, monkeypatch):
    requests, uploads = offline_generation(monkeypatch, [(800, 800)])
    logo = logo_asset(studio)
    body = {'tool': 'text_image', 'title': '标志海报', 'model_id': 'media:wavespeed-gpt-image-25-flare-edit',
            'input': {'prompt': '一幅节气海报', 'image_ids': [logo['id']], 'image_id': logo['id'],
                      'image_reference_roles': {logo['id']: 'logo'}, 'image_logo_position': 'top_right'},
            'options': {'requested_ratio': '9:16', 'requested_resolution': '1K'}}
    saved = studio.post('/api/studio/drafts', json=body)
    assert saved.status_code == 200, saved.text
    run = submit(studio, saved.json()).json()
    result = studio.post('/api/studio/runs/' + run['id'] + '/refresh').json()
    assert result['status'] == 'succeeded', result
    assert not uploads
    assert requests[0][0].endswith('/gpt-image-2.5-flare/text-to-image')
    assert 'images' not in requests[0][1] and '请在右上角留出' in requests[0][1]['prompt']
    record = next(a for a in studio.get('/api/studio/assets').json()['items'] if a['id'] == result['asset_ids'][0])
    image = Image.open(io.BytesIO(studio.get(record['file_url']).content))
    assert image.size == (720, 1280)
    assert image.getpixel((682, 29))[:3] == (128, 0, 100)
