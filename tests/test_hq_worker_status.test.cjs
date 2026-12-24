'use strict';

// Synthetic GitHub records only: these are not real worker identities or receipts.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const hq = require('../hq/app.js');

const REPO = 'nurislamtagirov444-wq/hydrac';
const ROOT = 'https://github.com/' + REPO;
const GENERATED = '2024-02-29T12:00:00Z'; // canonical, valid leap day
const BEFORE = '2024-02-29T11:55:00Z';
const SHA = 'ab01234567'.repeat(4);
const makeRecord = (kind, id) => ({ kind, id, at: BEFORE, source: SHA });

function sample() {
  const rows = [4, 3, 2, 9].map((inbox_pr, i) => ({
    id: 'D' + (i + 1),
    inbox_pr,
    last_work: makeRecord(i ? 'work_result' : 'ci_run', String(100 + i)),
    last_status: i ? makeRecord('status_receipt', String(200 + i)) : null,
    controller: ['local_return_verified', 'reported_return', 'unknown', 'reported_return'][i]
  }));
  return {
    schema: 'ssfx.worker_observation.v1',
    project: REPO,
    generated_at: GENERATED,
    identity_verified: false,
    live_telemetry: false,
    active_workers: null,
    rows
  };
}

function mustReject(value, note) {
  // A thrown error or explicit empty result is a refusal; returning a usable
  // (even "sanitized") snapshot for an invalid input is not.
  assert.equal(typeof hq.workerObservation, 'function');
  let got;
  try { got = hq.workerObservation(value); }
  catch { return; }
  assert.ok(got === null || got === undefined || got === false, note);
}

function invalidAfter(edit, note) {
  const s = sample();
  edit(s);
  mustReject(s, note);
}

test('complete ordered snapshots survive normalization without inventing fields', () => {
  for (const name of ['workerObservation', 'workerObservationFreshness', 'workerEvidenceLink'])
    assert.equal(typeof hq[name], 'function', name);

  const full = sample();
  const original = JSON.stringify(full);
  assert.deepEqual(hq.workerObservation(full), JSON.parse(original));
  assert.equal(JSON.stringify(full), original);

  const empty = sample();
  for (const row of empty.rows) {
    row.last_work = null;
    row.last_status = null;
    row.controller = 'unknown';
  }
  assert.deepEqual(hq.workerObservation(empty), empty);
});

test('schema and repository are exact; observation cannot become a live or identity claim', () => {
  for (const [key, vals] of [
    ['schema', ['ssfx.worker_observation.v2', 1]],
    ['project', [ROOT, REPO + '/', 'example/other']],
    ['identity_verified', [true, 0, 'false', null]],
    ['live_telemetry', [true, 0, 'false', null]],
    ['active_workers', [0, 4, 'unknown', false]]
  ]) for (const value of vals) invalidAfter(s => { s[key] = value; }, key);
  for (const key of Object.keys(sample()))
    invalidAfter(s => { delete s[key]; }, 'missing root field: ' + key);
  for (const key of ['dispatch', 'author', 'url', 'source_revision'])
    invalidAfter(s => { s[key] = 'not part of the schema'; }, 'extra root field: ' + key);
  for (const value of [null, [], 4, false]) mustReject(value, 'non-object');
});

test('roster, order and inbox mapping are fixed, not inferred from array length', () => {
  invalidAfter(s => s.rows.reverse(), 'reordered');
  invalidAfter(s => s.rows.pop(), 'missing row');
  invalidAfter(s => s.rows.push({ ...s.rows[3], id: 'D5' }), 'extra row');
  invalidAfter(s => { s.rows[2] = s.rows[1]; }, 'duplicate row');
  invalidAfter(s => { s.rows[2].id = 'd3'; }, 'noncanonical id');
  invalidAfter(s => { s.rows[2].id = 'G1'; }, 'non-executor');
  for (const n of [0, 1, 2, 3]) {
    invalidAfter(s => { s.rows[n].inbox_pr += 1; }, 'wrong inbox');
    invalidAfter(s => { s.rows[n].inbox_pr = String(s.rows[n].inbox_pr); }, 'string inbox');
  }
  for (const key of Object.keys(sample().rows[1]))
    invalidAfter(s => { delete s.rows[1][key]; }, 'missing row field: ' + key);
  invalidAfter(s => { s.rows[3].active = true; }, 'extra row field');
  for (const controller of ['running', 'verified', '', true, null])
    invalidAfter(s => { s.rows[0].controller = controller; }, 'controller enum');
});

test('work and status evidence have distinct exact types and provenance fields', () => {
  invalidAfter(s => { s.rows[0].last_status = makeRecord('status_receipt', '88'); }, 'D1 status');
  invalidAfter(s => { s.rows[0].last_work.kind = 'work_result'; }, 'D1 work');
  invalidAfter(s => { s.rows[1].last_work.kind = 'ci_run'; }, 'D2 work');
  invalidAfter(s => { s.rows[2].last_status.kind = 'work_result'; }, 'D3 status');
  invalidAfter(s => { s.rows[3].last_work.kind = 'status_receipt'; }, 'D4 work');
  for (const key of Object.keys(makeRecord('work_result', '1')))
    invalidAfter(s => { delete s.rows[2].last_work[key]; }, 'missing record field: ' + key);
  for (const key of ['body', 'url', 'author', 'html', 'principal'])
    invalidAfter(s => { s.rows[1].last_status[key] = '<b>fixture</b>'; }, 'extra record field: ' + key);
  for (const v of ['', 'a'.repeat(39), 'a'.repeat(41), 'A'.repeat(40),
                   'z'.repeat(40), ROOT, SHA + '\n', null])
    invalidAfter(s => { s.rows[3].last_work.source = v; }, 'not exact source SHA');
});

test('GitHub IDs remain canonical strings, including 18-digit IDs beyond JS safe integer', () => {
  const s = sample();
  s.rows[3].last_status.id = '999999999999999999';
  const normalized = hq.workerObservation(s);
  assert.equal(normalized.rows[3].last_status.id, '999999999999999999');
  for (const v of [3, 0, true, null, '', '01', '-1', '+1', '1.0', '1e5',
                   '1 ', '7\n', '７', '1'.repeat(19), '<i>1</i>'])
    invalidAfter(x => { x.rows[1].last_work.id = v; }, 'not canonical decimal string');
});

test('evidence uniqueness follows GitHub namespaces, not per-row uniqueness', () => {
  invalidAfter(s => { s.rows[3].last_work.id = s.rows[1].last_work.id; }, 'repeated work');
  invalidAfter(s => { s.rows[3].last_status.id = s.rows[1].last_status.id; }, 'repeated status');
  invalidAfter(s => { s.rows[2].last_status.id = s.rows[1].last_work.id; }, 'cross-row PR4 reuse');
  invalidAfter(s => { s.rows[1].last_status.id = s.rows[1].last_work.id; }, 'one PR4 id twice');
  const s = sample();
  s.rows[0].last_work.id = s.rows[1].last_status.id; // Actions run != PR comment
  assert.deepEqual(hq.workerObservation(s), s);
});

test('calendar-valid whole-second UTC stamps only; detail may equal but never exceed generation', () => {
  const s = sample();
  s.rows[1].last_status.at = GENERATED;
  assert.deepEqual(hq.workerObservation(s), s);
  const bad = ['2023-02-29T11:00:00Z', '2024-02-30T11:00:00Z',
    '2024-04-31T12:00:00Z', '2024-02-29T24:00:00Z', '2024-02-29T11:60:00Z',
    '2024-02-29T11:00:60Z', '2024-02-29T11:00:00.000Z',
    '2024-02-29T11:00:00+00:00', '2024-02-29', '2024-02-29T11:00:00z',
    GENERATED + '\n', 'not-a-date', 0, null];
  for (const at of bad) {
    invalidAfter(x => { x.generated_at = at; }, 'bad generation timestamp');
    invalidAfter(x => { x.rows[1].last_work.at = at; }, 'bad detail timestamp');
  }
  invalidAfter(x => { x.rows[2].last_status.at = '2024-02-29T12:00:01Z'; }, 'detail in future');
});

test('raw parser refuses duplicate members, excessive nesting and non-finite numeric input', () => {
  // Do not feed JSON.parse output for duplicate-key tests: first parse would
  // erase the repeated member. The panel transport must use strict parsing.
  const text = JSON.stringify(sample());
  for (const altered of [
    text.replace('"live_telemetry":false', '"live_telemetry":false,"live_telemetry":false'),
    text.replace('"id":"D2"', '"id":"D2","\\u0069d":"D2"'),
    text.replace('"kind":"ci_run"', '"kind":"ci_run","kind":"ci_run"'),
    text.replace('"active_workers":null', '"active_workers":1e999'),
    text.replace('"active_workers":null', '"active_workers":' + '['.repeat(80) + 'null' + ']'.repeat(80))
  ]) {
    assert.notEqual(altered, text);
    assert.throws(() => hq.strictJSON(altered));
  }
  assert.deepEqual(hq.workerObservation(hq.strictJSON(text)), sample());
  invalidAfter(s => { s.rows[2].last_work.id = '9'.repeat(16385); }, 'oversize field');
});

test('freshness has inclusive 1800-second boundary and no inferred live state', () => {
  const s = hq.workerObservation(sample());
  const cases = [
    [GENERATED, 'fresh'],
    ['2024-02-29T12:30:00Z', 'fresh'],
    ['2024-02-29T12:30:01Z', 'stale'],
    ['2024-03-01T12:00:00Z', 'stale'],
    ['2024-02-29T11:59:59Z', 'unknown']
  ];
  for (const [asOf, expected] of cases)
    assert.equal(hq.workerObservationFreshness(s, asOf), expected, asOf);
  for (const asOf of [null, '', 'bad-clock'])
    assert.equal(hq.workerObservationFreshness(s, asOf), 'unknown');
  assert.equal(hq.workerObservationFreshness(null, GENERATED), 'unknown');
  assert.equal(s.active_workers, null);
  assert.equal(s.live_telemetry, false);
  assert.equal(s.identity_verified, false);
});

test('evidence links use the one fixed repository and the correct numeric namespace', () => {
  for (const kind of ['ci_run', 'work_result', 'status_receipt']) {
    const record = makeRecord(kind, '999999999999999999');
    const suffix = kind === 'ci_run' ? '/actions/runs/' : '/pull/4#issuecomment-';
    assert.equal(hq.workerEvidenceLink(record), ROOT + suffix + record.id);
  }
  const badRecords = ['https://example.invalid/a', '../4', '2#fragment', '01',
                    '<b>7</b>', '4\n'].map(id => makeRecord('work_result', id));
  badRecords.push(makeRecord('dispatch', '42'));
  for (const bad of badRecords) {
    let link;
    try { link = hq.workerEvidenceLink(bad); } catch { continue; }
    assert.ok(link == null || link === false || link === '', 'no usable link for invalid id/kind');
  }
});


test('controller local return is D1-only and fetched raw number lexemes are exact', () => {
  for (const i of [1,2,3]) invalidAfter(s=>{s.rows[i].controller='local_return_verified';},'remote local claim');
  const raw=JSON.stringify(sample());
  assert.deepEqual(hq.workerObservation(raw),sample());
  for (const lex of ['3.0','3e0','3E+0']) mustReject(raw.replace('"inbox_pr":3','"inbox_pr":'+lex),'noncanonical raw integer');
  mustReject(raw.replace('"generated_at":"'+GENERATED+'"','"generated_at":"0000-01-01T00:00:00Z"'),'year zero');
  mustReject('\ufeff'+raw,'BOM');
  mustReject(raw+' '.repeat(16385),'raw size cap');
});
