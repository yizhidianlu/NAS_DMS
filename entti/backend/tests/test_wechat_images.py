"""WeChat suffix mismatch regression; only generated synthetic pictures."""
import hashlib
from pathlib import Path

import pytest
from app.config import settings
from tests.test_api import make_case, upload
from tests.test_images import picture

FORMATS=[('jpg','JPEG'),('jpeg','JPEG'),('png','PNG'),('webp','WEBP'),('bmp','BMP')]
CANONICAL={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp','BMP':'.bmp'}
MISMATCHES=[(ext,fmt) for ext,declared in FORMATS for fmt in CANONICAL if fmt!=declared]

@pytest.fixture(autouse=True)
def space(monkeypatch): monkeypatch.setattr(settings,'upload_min_free_bytes',0)

@pytest.mark.parametrize('ext,fmt',MISMATCHES)
def test_mislabeled_image_upload_to_archive(client,ext,fmt):
    data=picture(fmt)
    name='synthetic-wechat.'+ext
    response=upload(client,name,data)
    assert response.status_code==201,response.text
    assert response.json()['name']==name
    item=client.get('/api/inbox').json()['items'][0]
    assert item['qc_flags']==[] and item['meta']['codec']==fmt.lower()
    assert item['meta']['actual_suffix']==CANONICAL[fmt] and item['meta']['suffix_mismatch']
    assert (settings.inbox_dir/name).read_bytes()==data
    case=make_case(client)
    body=dict(rel_path=response.json()['rel_path'],case_id=case['id'])
    preview=client.post('/api/inbox/preview',json=body)
    assert preview.status_code==200,preview.text
    assert preview.json()['new_name'].endswith(CANONICAL[fmt])
    archived=client.post('/api/inbox/ingest',json=body)
    assert archived.status_code==201,archived.text
    assert archived.json()['final_name']==preview.json()['new_name']
    assert Path(archived.json()['path']).read_bytes()==data
    assert archived.json()['sha256']==hashlib.sha256(data).hexdigest()
    saved=client.get(f'/api/cases/{case["id"]}').json()
    assert saved['image_count']==1 and saved['video_count']==0
    attachment=saved['images'][0]
    assert attachment['original_name']==name
    download=client.get(f'/api/videos/{attachment["id"]}/file')
    assert download.content==data and download.headers['content-type'].startswith('image/'+('jpeg' if fmt=='JPEG' else fmt.lower()))
    assert client.get(f'/api/videos/{attachment["id"]}/thumbnail').status_code==200
    assert upload(client,'duplicate.jpg',data).status_code==409

@pytest.mark.parametrize('fmt',['PNG','WEBP','BMP'])
def test_shared_folder_jpg_uses_actual_format_without_upload(client,fmt):
    data=picture(fmt)
    source=settings.inbox_dir/'synthetic-shared.jpg'
    source.write_bytes(data)
    case=make_case(client)
    result=client.post('/api/inbox/ingest',json=dict(rel_path=source.name,case_id=case['id']))
    assert result.status_code==201,result.text
    assert result.json()['final_name'].endswith(CANONICAL[fmt])
    assert Path(result.json()['path']).read_bytes()==data

@pytest.mark.parametrize('data',[b'not an image',picture('WEBP')[:24],picture('GIF')])
def test_jpg_corrupt_or_unsupported_still_rejected(client,data):
    response=upload(client,'synthetic-bad.jpg',data)
    assert response.status_code==400,response.text
    assert client.get('/api/inbox').json()['count']==0
    assert not list((settings.inbox_dir/'.uploading').glob('*.part'))
