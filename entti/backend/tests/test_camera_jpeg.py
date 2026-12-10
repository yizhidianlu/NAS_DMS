"""Synthetic MPF/MPO camera JPEGs; never use clinical photos as fixtures."""
import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

from app.config import settings
from app.services.media import probe_image
from tests.test_api import make_case, upload


def camera_jpeg(orientation=1):
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[274] = orientation
    Image.new('RGB', (120, 80), 'navy').save(
        buf, format='MPO', save_all=True, exif=exif,
        append_images=[Image.new('RGB', (30, 20), 'orange')])
    data = buf.getvalue()
    with Image.open(io.BytesIO(data)) as im:
        assert im.format == 'MPO' and im.n_frames == 2
    return data


@pytest.fixture(autouse=True)
def upload_space(monkeypatch):
    monkeypatch.setattr(settings, 'upload_min_free_bytes', 0)


@pytest.mark.parametrize('name', ['IMG_3287.JPG', 'camera.jpeg', 'wechat.jpg', 'mislabeled.png'])
def test_camera_jpeg_upload_archive_download(client, name):
    data = camera_jpeg()
    response = upload(client, name, data)
    assert response.status_code == 201, response.text
    entry = client.get('/api/inbox').json()['items'][0]
    assert entry['qc_flags'] == []
    assert entry['meta']['codec'] == 'jpeg'
    assert entry['meta']['source_format'] == 'MPO'
    assert (entry['meta']['width'], entry['meta']['height']) == (120, 80)
    assert (settings.inbox_dir / response.json()['rel_path']).read_bytes() == data
    case = make_case(client)
    body = dict(rel_path=response.json()['rel_path'], case_id=case['id'])
    preview = client.post('/api/inbox/preview', json=body)
    assert preview.status_code == 200, preview.text
    archived = client.post('/api/inbox/ingest', json=body)
    assert archived.status_code == 201, archived.text
    result = archived.json()
    assert result['final_name'] == preview.json()['new_name']
    assert result['final_name'].endswith('.jpeg' if name.endswith('.jpeg') else '.jpg')
    assert Path(result['path']).read_bytes() == data
    assert result['sha256'] == hashlib.sha256(data).hexdigest()
    detail = client.get(f'/api/cases/{case["id"]}').json()
    assert detail['image_count'] == 1 and detail['video_count'] == 0
    assert detail['images'][0]['original_name'] == response.json()['name']
    download = client.get(f'/api/videos/{result["video_id"]}/file')
    assert download.content == data
    assert download.headers['content-type'].startswith('image/jpeg')
    thumbnail = client.get(f'/api/videos/{result["video_id"]}/thumbnail')
    assert thumbnail.status_code == 200
    with Image.open(io.BytesIO(thumbnail.content)) as im:
        assert im.format == 'JPEG' and im.size == (120, 80)
        # Primary navy image, not the small orange auxiliary frame.
        assert im.getpixel((60, 40))[2] > 100 and im.getpixel((60, 40))[0] < 10
    assert upload(client, 'duplicate.jpg', data).status_code == 409


def test_camera_jpeg_shared_folder_orientation(client):
    data = camera_jpeg(6)
    (settings.inbox_dir / 'shared.JPG').write_bytes(data)
    case = make_case(client)
    response = client.post('/api/inbox/ingest', json=dict(rel_path='shared.JPG', case_id=case['id']))
    assert response.status_code == 201, response.text
    saved = client.get(f'/api/cases/{case["id"]}').json()['images'][0]
    assert (saved['width'], saved['height']) == (80, 120)
    thumbnail = client.get(f'/api/videos/{saved["id"]}/thumbnail')
    with Image.open(io.BytesIO(thumbnail.content)) as im:
        assert im.size == (80, 120)
    assert Path(response.json()['path']).read_bytes() == data


def test_camera_jpeg_corrupt_primary_rejected(client):
    data = camera_jpeg()
    response = upload(client, 'broken.jpg', data[:data.index(b'\xff\xd9') - 10])
    assert response.status_code == 400, response.text
    assert client.get('/api/inbox').json()['count'] == 0
    assert not list((settings.inbox_dir / '.uploading').glob('*.part'))


def test_camera_jpeg_pixel_limit(tmp_path, monkeypatch):
    source = tmp_path / 'large.jpg'
    source.write_bytes(camera_jpeg())
    monkeypatch.setattr(Image.Image, 'width', property(lambda self: 40_000_001))
    result = probe_image(source)
    assert not result['available'] and '4000' in result['error']


def test_unsupported_format_error_names_detected_format(client):
    buf = io.BytesIO()
    Image.new('RGB', (20, 20)).save(buf, format='TIFF')
    response = upload(client, 'unsupported.jpg', buf.getvalue())
    assert response.status_code == 400 and 'TIFF' in response.json()['detail']
