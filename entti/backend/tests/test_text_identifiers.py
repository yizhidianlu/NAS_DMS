"""Raw identifiers across forms and portable archive names."""
import datetime as dt
import re
from pathlib import Path

import pytest

from app.services import naming
from tests.test_api import healthy_form, make_case, upload
from tests.test_images import picture


@pytest.mark.parametrize('identifier', ['AB-12', 'ab-12', ' 00A-12  34 ', '=00B-0042',
                                       'ID_1', '../12\\34:*?', '病案甲-１２', ' 123 '])
@pytest.mark.parametrize('seq', [None, 1, 2])
def test_text_filename_roundtrip_is_portable(identifier,seq):
    filename = naming.build_filename('20310312','hecheng',identifier,'png',seq=seq)
    assert re.fullmatch(r'[a-z0-9_.-]+',filename)
    assert naming.parse_filename(filename) == {
        'surgery_date': dt.date(2031,3,12),
        'name_pinyin':'hecheng','hospital_id':identifier,'seq':seq}


def test_identifiers_cannot_collide_on_case_insensitive_shares():
    identifiers = ['A','a',' A','A ','AB','A B','A  B','A/B','A\\B','AB_1','123','0123',' 123','123 ']
    filenames = [naming.build_filename('20310312','hecheng',x,'mp4') for x in identifiers]
    assert len(set(f.casefold() for f in filenames)) == len(identifiers)
    assert filenames[10] == '20310312hecheng123.mp4'


@pytest.mark.parametrize('token', ['a','az','123','my======'])
def test_malformed_encoded_archive_name_is_rejected(token):
    with pytest.raises(naming.NamingError):
        naming.parse_filename('20310312hecheng__id-'+token+'.png')


def test_schedule_edit_and_case_form_preserve_every_space(client):
    original = ' 00A-12  34 '
    body = {'date':'2031-03-12','room':'E05','name':'合成原文',
            'hospital_id':original,'first_line':'合成一线'}
    assert client.post('/api/schedule',json=[body]).status_code == 201
    row = client.get('/api/schedule',params={'date':body['date']}).json()[0]
    case = client.post('/api/cases',json={**row,'surgery_date':body['date'],'schedule_id':row['id']}).json()
    updated = ' New-00A  12 '
    response = client.put('/api/schedule/%s' % row['id'],json={**body,'hospital_id':updated})
    assert response.status_code == 200 and response.json()['hospital_id'] == updated
    assert client.get('/api/cases/%s' % case['id']).json()['hospital_id'] == updated
    final = ' =ID-00B 42 '
    response = client.put('/api/cases/%s' % case['id'],json=healthy_form(
        name='合成原文',name_pinyin=case['name_pinyin'],surgery_date=body['date'],hospital_id=final))
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved['hospital_id'] == saved['form']['hospital_id'] == final
    assert not any(e['field']=='hospital_id' for e in saved['errors'])


def test_text_identifier_archives_images_and_video_with_separate_sequences(client,monkeypatch):
    from app.config import settings
    from app.services import media
    monkeypatch.setattr(settings,'upload_min_free_bytes',0)
    monkeypatch.setattr(media,'FFPROBE','missing-probe')
    monkeypatch.setattr(media,'FFMPEG','missing-encoder')
    identifier = ' 00A-12 34 '
    case = make_case(client,hospital_id=identifier)
    def archive(filename,data):
        r = upload(client,filename,data)
        assert r.status_code == 201, r.text
        r = client.post('/api/inbox/ingest',json={'case_id':case['id'],'rel_path':r.json()['rel_path']})
        assert r.status_code == 201, r.text
        assert naming.parse_filename(r.json()['final_name'])['hospital_id'] == identifier
        return r.json()
    video = archive('one.mp4',b'synthetic clip one')
    first = archive('one.png',picture())
    second = archive('two.png',picture(color='blue'))
    assert len(second['renamed']) == 1 and second['renamed'][0]['video_id'] == first['video_id']
    assert Path(video['path']).is_file()
    assert Path(second['path']).parent.name == 'images'
    other_video = archive('two.mp4',b'synthetic clip two')
    assert len(other_video['renamed']) == 1 and other_video['renamed'][0]['video_id'] == video['video_id']
    detail = client.get('/api/cases/%s' % case['id']).json()
    assert detail['hospital_id'] == identifier
    assert [im['seq'] for im in detail['images']] == [1,2]
    assert [v['seq'] for v in detail['videos']] == [1,2]
    same = client.put('/api/cases/%s' % case['id'],json=healthy_form(hospital_id=identifier))
    assert same.status_code == 200 and same.json()['hospital_id'] == identifier
    changed = client.put('/api/cases/%s' % case['id'],json=healthy_form(hospital_id=identifier.strip()))
    assert changed.status_code == 409


def test_live_filename_preview_uses_same_naming_rule(client):
    values = {'surgery_date':'2031-03-12','name_pinyin':'hecheng','hospital_id':' Ab-12 34 '}
    result = client.post('/api/form/compute',json=values).json()
    assert result['filename_preview'] == naming.build_filename('20310312','hecheng',values['hospital_id'],'mp4')
    assert result['filename_preview_error'] is None


def test_whitespace_is_retained_and_can_be_backfilled_without_duplicate(client):
    row = {'date':'2031-03-12','room':'E05','name':'合成留空','first_line':'合成一线'}
    assert client.post('/api/schedule',json=[row]).status_code == 201
    assert client.post('/api/schedule',json=[dict(row,hospital_id='  ')]).status_code == 201
    first = client.get('/api/schedule',params={'date':row['date']}).json()[0]
    assert first['hospital_id'] == '  '
    assert client.post('/api/schedule',json=[dict(row,hospital_id=' A-12 ')]).status_code == 201
    saved = client.get('/api/schedule',params={'date':row['date']}).json()
    assert len(saved) == 1 and saved[0]['id'] == first['id'] and saved[0]['hospital_id'] == ' A-12 '


def test_overlong_identifier_is_saved_without_truncation_but_never_moved(client,monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings,'upload_min_free_bytes',0)
    identifier = 'A'*200
    case = make_case(client,hospital_id=identifier)
    assert case['hospital_id'] == identifier
    rel = upload(client,'long.png',picture()).json()['rel_path']
    for endpoint in ('preview','ingest'):
        r = client.post('/api/inbox/'+endpoint,json={'rel_path':rel,'case_id':case['id']})
        assert r.status_code == 400 and '255' in r.json()['detail']
    assert (settings.inbox_dir/rel).is_file()
    assert not list(settings.videos_dir.rglob('*.png'))
    assert client.get('/api/cases/%s' % case['id']).json()['hospital_id'] == identifier
