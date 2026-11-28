import csv
import io

import pytest
from fastapi.testclient import TestClient

from berthclock.api import create_app
from berthclock.berth_ledger.storage import DemurrageRegister
from berthclock.variance_review.storage import VarianceRegister


@pytest.fixture
def client(dispute_docket_desk, tmp_path):
    db = tmp_path / 'integration.sqlite3'
    return TestClient(create_app(dispute_docket_desk, DemurrageRegister(db), VarianceRegister(db)))


def test_variance_endpoint_returns_per_ticket_decisions_and_quarantine(client):
    payload = client.get('/api/variance').json()
    worksheet = payload['worksheet']
    assert payload['version'] == 0
    assert worksheet['freeze_at'] == '2026-10-15T12:00:00+00:00'
    assert len(worksheet['lines']) == 19
    assert worksheet['totals']['decisions'] == {'核减': 4, '维持': 11, '补证后复核': 4}
    reasons = {item['reason'] for item in worksheet['quarantined']}
    assert {'late_bill', 'no_visible_ticket'} <= reasons
    # 迟到样本未进入底稿行
    line_keys = {line['key'] for line in worksheet['lines']}
    assert '1701-0901' not in line_keys


def test_variance_csv_carries_reduction_hours_next_to_evidence(client):
    text = client.get('/api/variance.csv').text
    rows = {row['单据']: row for row in csv.DictReader(io.StringIO(text.lstrip('﻿')))}
    reduced = next(row for row in rows.values() if row['结论'] == '核减')
    assert float(reduced['核减小时']) > 0
    assert float(reduced['核减金额']) > 0
    assert reduced['证据依据'] and reduced['证据等级'] == 'strong'
    assert client.get('/api/variance.csv').headers['content-disposition'].startswith('attachment')


def test_variance_signing_replay_stale_and_version_readback(client):
    preview = client.get('/api/variance').json()
    body = {'document': preview['document'], 'expected_version': 0, 'operator': '接口签发员'}
    first = client.post('/api/variance/releases', json=body)
    assert first.status_code == 200 and first.json()['version'] == 1
    # 同稿重发幂等：即便带旧版本号也回到同一版本
    retry = client.post('/api/variance/releases', json={**body, 'expected_version': 5})
    assert retry.json()['replay'] is True and retry.json()['version'] == 1
    # 摘要不匹配（稿已变化）返回 409
    tampered = client.post('/api/variance/releases',
                           json={'document': '0' * 64, 'expected_version': 1, 'operator': '篡改'})
    assert tampered.status_code == 409
    # 不同稿配过期台账版本同样冲突
    worksheet = preview['worksheet']
    changed = {**worksheet, 'rate_per_hour': worksheet['rate_per_hour'] + 1}
    from berthclock.berth_ledger.export import digest
    stale = client.post('/api/variance/releases',
                        json={'document': digest(changed), 'expected_version': 0, 'operator': '过期版本'})
    assert stale.status_code == 409
    # 落库版本可逐票追查
    stored = client.get('/api/variance/releases/1').json()
    assert len(stored['worksheet']['lines']) == 19
    assert stored['release']['document'] == preview['document']
    assert client.get('/api/variance/releases/99').status_code == 404
    listing = client.get('/api/variance/releases').json()
    assert listing['version'] == 1 and len(listing['items']) == 1


def test_variance_register_is_independent_from_dispatch_ledger(client):
    # 调度台账与差异底稿共用 SQLite 文件，但版本序列独立
    plan = client.get('/api/plan').json()
    client.post('/api/releases', json={
        'document': plan['document'], 'expected_version': 0,
        'budget': plan['plan']['budget'], 'operator': '调度签发'})
    preview = client.get('/api/variance').json()
    assert preview['version'] == 0
    issued = client.post('/api/variance/releases', json={
        'document': preview['document'], 'expected_version': 0, 'operator': '差异签发'}).json()
    assert issued['version'] == 1
    assert client.get('/healthz').json()['version'] == 1
