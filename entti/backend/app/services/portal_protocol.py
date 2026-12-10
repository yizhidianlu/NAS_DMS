"""Offline form handoff, shared by NAS and the separate portal.

The file is JSON, never pickle/HTML or an executable archive. IDs stay strings.
V2 needs no manually shared secret: return rows use per-case capabilities.
V1 retains the old paired-server signature. Neither format encrypts the file.
"""
import hashlib
import hmac
import json
import math

from .form_schema import load_schema

PROTOCOL = 'entti-forms/1'
AUTO_PROTOCOL = 'entti-forms/2'
MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 500
IDENTITY = {'name', 'name_pinyin', 'hospital_id', 'surgery_date'}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def seal(payload, key):
    if len(key) < 32:
        raise ValueError('配对密钥至少需要 32 个字符')
    return {'payload': payload, 'signature': hmac.new(key.encode(), canonical(payload), hashlib.sha256).hexdigest()}


def unseal(envelope, key, kind):
    if not isinstance(envelope, dict) or set(envelope) != {'payload', 'signature'}:
        raise ValueError('不是 ENT-TI 表单交接文件')
    payload = envelope['payload']
    if not isinstance(payload, dict) or not isinstance(envelope['signature'], str):
        raise ValueError('文件结构不正确')
    expected = seal(payload, key)['signature']
    if not hmac.compare_digest(expected, envelope['signature']):
        raise ValueError('文件校验失败，文件已修改或来自其他配对的网站')
    return validate_payload(payload, kind, PROTOCOL)


def validate_payload(payload, kind, protocol):
    if payload.get('protocol') != protocol or payload.get('kind') != kind:
        raise ValueError('交接文件类型或版本不兼容')
    schema = load_schema()
    accepted_versions = [schema['version'], *schema.get('compatible_versions', [])]
    if payload.get('form_version') not in accepted_versions:
        raise ValueError('表单版本不一致，请同步新版后重新导出')
    rows = payload.get('rows')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError('文件必须包含 1 至 500 个病例')
    ids = [r.get('id') for r in rows if isinstance(r, dict)]
    if len(ids) != len(rows) or any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('病例标识缺失或重复')
    return payload


def pack_transfer(payload):
    """Transport checksum detects corruption; return rows are separately authenticated."""
    return {'payload':payload, 'checksum':digest(payload)}


def unpack_transfer(envelope, kind):
    if not isinstance(envelope, dict) or set(envelope) != {'payload','checksum'}:
        raise ValueError('不是 ENT-TI 新版表单交接文件')
    payload=envelope['payload']
    if not isinstance(payload,dict) or not isinstance(envelope['checksum'],str):
        raise ValueError('文件结构不正确')
    if not hmac.compare_digest(digest(payload),envelope['checksum']):
        raise ValueError('交接文件内容校验失败，请重新导出完整文件')
    return validate_payload(payload,kind,AUTO_PROTOCOL)


def transfer_capability(secret, site, row_id, base):
    return hmac.new(secret.encode(),canonical([AUTO_PROTOCOL,site,row_id,base]),hashlib.sha256).hexdigest()


def sign_transfer_row(row, capability, form_version):
    context=dict(protocol=AUTO_PROTOCOL,form_version=form_version,row=row)
    return dict(row,signature=hmac.new(capability.encode(),canonical(context),hashlib.sha256).hexdigest())


def verify_transfer_row(row, capability, form_version):
    content={k:v for k,v in row.items() if k!='signature'}
    expected=sign_transfer_row(content,capability,form_version)['signature']
    if not isinstance(row.get('signature'),str) or not hmac.compare_digest(expected,row['signature']):
        raise ValueError('回传校验失败，请使用原待填文件在网站填写并重新导出')


def parse_file(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError('表单文件不能超过 5 MiB')
    def unique(pairs):
        result = {}
        for k, v in pairs:
            if k in result:
                raise ValueError('JSON 含有重复字段')
            result[k] = v
        return result
    try:
        return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError('非法数字')))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError('无法读取表单文件，请选择 ENT-TI 导出的 .entti.json 交接文件') from exc


def check_answers(answers, schema=None):
    """Strict shape/type validation BEFORE the shared clinical scoring code.

    Clinical incompleteness is allowed as a draft, arbitrary fields are not.
    """
    schema = schema or load_schema()
    if not isinstance(answers, dict) or len(canonical(answers)) > 128 * 1024:
        raise ValueError('单例表单格式不正确或内容过长')
    fields = {}
    for section in schema['sections']:
        for field in section['fields']:
            if field['type'] == 'computed':
                continue
            fields[field['key']] = field
            if field['type'] == 'checkbox_group':
                fields[field['gate']['key']] = dict(type='boolean')
                for item in field['items']:
                    if item.get('grades'):
                        fields[item['grades']['key']] = dict(type='radio', options=item['grades']['options'])
    for key, value in answers.items():
        if key not in fields:
            raise ValueError('表单包含未知字段：' + key)
        if value is None or value == '':
            continue
        field, valid = fields[key], True
        kind = field['type']
        if kind in ('text', 'date'):
            valid = isinstance(value, str) and len(value) <= 4000
        elif kind == 'number':
            valid = type(value) in (int, float) and math.isfinite(value)
            if valid and key in ('attempts', 'ids_n1', 'ids_n2', 'ids_n3'):
                valid = int(value) == value
            if valid:
                valid = field.get('min', -float('inf')) <= value <= field.get('max', float('inf'))
        elif kind in ('boolean', 'checkbox'):
            valid = type(value) is bool
        elif kind == 'radio':
            valid = any(type(value) is type(o['value']) and value == o['value'] for o in field['options'])
        elif kind in ('checkbox_group', 'checkbox_multi'):
            if key == 'tool' and isinstance(value, str): value = [value]  # legacy signed files stay byte-for-byte unchanged
            allowed = [i['key'] for i in field['items']] if kind == 'checkbox_group' else [i['value'] for i in field['options']]
            valid = isinstance(value, list) and len(value) <= len(allowed) and all(v in allowed for v in value)
            if valid:
                valid = len(set(value)) == len(value)
        elif kind == 'side_matrix':
            valid = isinstance(value, dict)
            if valid:
                row_keys = {r['key'] for r in field['rows']}
                sides = {s['value'] for s in field['sides']}
                valid = all(k in row_keys and isinstance(v, list) and all(s in sides for s in v)
                            and len(v) == len(set(v)) for k, v in value.items())
        if not valid:
            raise ValueError('字段取值不正确：' + field.get('label', key))
    return answers


def form_keys():
    """Existing NAS forms also carry display-only schedule fields; don't transmit those as answers."""
    result = set()
    for section in load_schema()['sections']:
        for f in section['fields']:
            if f['type'] != 'computed':
                result.add(f['key'])
            if f['type'] == 'checkbox_group':
                result.add(f['gate']['key'])
                result.update(it['grades']['key'] for it in f['items'] if it.get('grades'))
    return result
