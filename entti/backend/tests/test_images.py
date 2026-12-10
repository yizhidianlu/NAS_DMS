"""Raster uploads must not change video completeness, QC or numbering."""
import io
from pathlib import Path

import pytest
from PIL import Image

from tests.test_api import make_case, upload


def picture(fmt='PNG', color='red', size=(60, 40)):
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def local_upload_space(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'upload_min_free_bytes', 0)


@pytest.mark.parametrize('ext,fmt', [('jpg','JPEG'), ('jpeg','JPEG'), ('png','PNG'),
                                    ('webp','WEBP'), ('bmp','BMP')])
def test_image_full_flow_without_video_tools(client, monkeypatch, ext, fmt):
    from app.services import media
    monkeypatch.setattr(media, 'FFPROBE', 'missing-probe')
    monkeypatch.setattr(media, 'FFMPEG', 'missing-encoder')
    case = make_case(client)
    data = picture(fmt)
    r = upload(client, '合成图片.' + ext.upper(), data)
    assert r.status_code == 201, r.text
    rel = r.json()['rel_path']
    inbox = client.get('/api/inbox').json()['items'][0]
    assert inbox['media_type'] == 'image'
    assert inbox['meta']['width'] == 60 and inbox['meta']['height'] == 40
    assert inbox['qc_flags'] == []
    body = {'rel_path': rel, 'case_id': case['id']}
    preview = client.post('/api/inbox/preview', json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()['media_type'] == 'image'
    r = client.post('/api/inbox/ingest', json=body)
    assert r.status_code == 201, r.text
    result = r.json()
    assert Path(result['path']).parent.name == 'images'
    detail = client.get('/api/cases/%s' % case['id']).json()
    assert detail['videos'] == [] and detail['video_count'] == 0
    assert len(detail['images']) == detail['image_count'] == 1
    assert any(i['code'] == 'no_video' for i in detail['issues'])
    attachment = detail['images'][0]
    assert attachment['has_thumbnail'] and not attachment['playable']
    response = client.get('/api/videos/%s/file' % result['video_id'])
    assert response.content == data and response.headers['content-type'].startswith('image/')
    assert client.get('/api/videos/%s/thumbnail' % result['video_id']).status_code == 200
    stats = client.get('/api/stats/overview').json()
    assert stats['videos_total'] == stats['videos_bytes'] == stats['video_qc_issues'] == 0
    assert stats['images_total'] == stats['missing_video'] == 1
    assert stats['images_bytes'] == len(data)
    assert client.get('/api/stats/video-quality').json()['total'] == 0
    report = client.get('/api/stats/weekly-report').json()
    assert report['videos'] == 0 and report['images'] == 1 and len(report['missing_video']) == 1
    assert client.get('/api/cases', params={'has_video':'true'}).json()['total'] == 0
    assert client.get('/api/cases', params={'has_video':'false'}).json()['total'] == 1
    assert upload(client, 'copy.'+ext, data).status_code == 409


@pytest.mark.parametrize('name,data', [('broken.png', b'not an image'),
                                     ('unsupported.jpg', picture('GIF')),
                                     ('truncated.png', picture()[:40])])
def test_invalid_images_never_enter_inbox(client, name, data):
    from app.config import settings
    r = upload(client, name, data)
    assert r.status_code == 400 and '图片' in r.json()['detail']
    assert client.get('/api/inbox').json()['count'] == 0
    assert not list((settings.inbox_dir/'.uploading').glob('*.part'))


def test_image_stream_size_limit_cleans_partial(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'image_upload_max_bytes', 20)
    r = client.post('/api/inbox/upload', params={'filename':'large.png'},
                    content=iter([b'x'*15, b'y'*15]))
    assert r.status_code == 413
    assert not list((settings.inbox_dir/'.uploading').glob('*.part'))


def test_invalid_shared_folder_image_cannot_be_archived(client):
    from app.config import settings
    case = make_case(client)
    src = settings.inbox_dir/'bad.png'
    src.write_bytes(b'not an image')
    for endpoint in ('preview','ingest'):
        r = client.post('/api/inbox/'+endpoint, json={'rel_path':'bad.png','case_id':case['id']})
        assert r.status_code == 400
    assert src.exists() and not list(settings.videos_dir.rglob('*.png'))


def test_image_numbering_does_not_rename_video_and_deletion_unlocks(client, monkeypatch):
    from app.config import settings
    from app.services import media
    # The video fixture need not decode: this checks grouping/file invariants, not codecs.
    monkeypatch.setattr(media, 'FFPROBE', 'missing-probe')
    monkeypatch.setattr(media, 'FFMPEG', 'missing-encoder')
    case = make_case(client)
    def archive(name, data):
        rel = upload(client, name, data).json()['rel_path']
        response = client.post('/api/inbox/ingest', json={'rel_path':rel,'case_id':case['id']})
        assert response.status_code == 201, response.text
        return response.json()
    video = archive('clip.mp4', b'synthetic video bytes')
    photo1 = archive('one.png', picture())
    photo2 = archive('two.jpg', picture('JPEG','blue'))
    assert photo1['renamed'] == []
    assert len(photo2['renamed']) == 1 and photo2['renamed'][0]['video_id'] == photo1['video_id']
    assert Path(video['path']).is_file()
    detail = client.get('/api/cases/%s' % case['id']).json()
    assert detail['videos'][0]['final_name'] == video['final_name']
    assert [im['seq'] for im in detail['images']] == [1,2]
    for item in [video, photo1]:
        assert client.delete('/api/videos/%s' % item['video_id']).status_code == 200
        assert client.get('/api/cases/%s' % case['id']).json()['pinyin_locked']
    assert client.delete('/api/videos/%s' % photo2['video_id']).status_code == 200
    assert not client.get('/api/cases/%s' % case['id']).json()['pinyin_locked']
    assert len(list((settings.data_dir/'trash').iterdir())) == 3


def test_oriented_photo_dimensions_and_thumbnail(client):
    im = Image.new('RGB', (30, 60), 'green')
    exif = Image.Exif()
    exif[274] = 6
    buf = io.BytesIO()
    im.save(buf, format='JPEG', exif=exif)
    r = upload(client, 'phone.jpg', buf.getvalue())
    assert r.status_code == 201
    case = make_case(client)
    r = client.post('/api/inbox/ingest',json={'rel_path':r.json()['rel_path'],'case_id':case['id']})
    d = client.get('/api/cases/%s' % case['id']).json()['images'][0]
    assert (d['width'], d['height']) == (60, 30)
    thumb = client.get('/api/videos/%s/thumbnail' % r.json()['video_id'])
    with Image.open(io.BytesIO(thumb.content)) as preview:
        assert preview.size == (60, 30)
