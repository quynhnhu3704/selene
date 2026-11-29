import test from 'node:test';
import assert from 'node:assert/strict';
import { promotionPhase, selectPromotions } from '../src/utils/promotionList.js';

const now = Date.parse('2026-11-29T00:00:00Z');
test('lifecycle uses actual dates and quantities, including boundaries and unlimited use', () => {
  assert.equal(promotionPhase({ start_date: '2026-11-30' }, now), 'upcoming');
  assert.equal(promotionPhase({ start_date: new Date(now).toISOString() }, now), 'active');
  assert.equal(promotionPhase({ end_date: new Date(now).toISOString() }, now), 'expired');
  assert.equal(promotionPhase({ quantity_limit: 10, used_quantity: 10 }, now), 'out_of_stock');
  assert.equal(promotionPhase({ quantity_limit: 0, used_quantity: 100 }, now), 'active');
});

const rows = [
  { promotion_id: 'a', name: 'Áo', status: 'active', created_at: '2026-01-03', used_quantity: 2, start_date: '2026-12-01' },
  { promotion_id: 'b', name: 'Bộ', status: 'inactive', created_at: '2026-01-01', used_quantity: 9, start_date: '2026-12-01' },
  { promotion_id: 'c', name: 'Đầm', status: 'active', created_at: '2026-01-02', used_quantity: 5, end_date: '2026-11-01' },
];
test('manual switch and lifecycle filters combine, with matching display status', () => {
  assert.deepEqual(selectPromotions(rows, { phase: 'upcoming', status: 'active' }, now).map(p => p.promotion_id), ['a']);
  assert.deepEqual(selectPromotions(rows, { phase: 'upcoming', status: 'inactive' }, now).map(p => p.promotion_id), ['b']);
  assert.equal(selectPromotions(rows, { phase: 'expired' }, now)[0].display_status, 'expired');
});

test('all six orders apply to the complete list before taking a page', () => {
  const expected = { newest: 'acb', oldest: 'bca', usage_desc: 'bca', usage_asc: 'acb', az: 'abc', za: 'cba' };
  for (const [sort, ids] of Object.entries(expected)) {
    const result = selectPromotions(rows, { sort }, now);
    assert.equal(result.map(p => p.promotion_id).join(''), ids, sort);
    assert.equal(result.slice(1, 2)[0].promotion_id, ids[1], sort);
  }
});


test('applying date window combines independently with manual status tabs', () => {
  const current = { promotion_id: 'current', status: 'active', start_date: new Date(now).toISOString(), end_date: '2026-12-01', quantity_limit: 10, used_quantity: 9 };
  const entries = [
    current,
    { ...current, promotion_id: 'locked', status: 'paused' },
    { ...current, promotion_id: 'inactive', status: 'inactive' },
    { ...current, promotion_id: 'future', start_date: '2026-11-30' },
    { ...current, promotion_id: 'expired', end_date: new Date(now).toISOString() },
    { ...current, promotion_id: 'exhausted', used_quantity: 10 },
    { ...current, promotion_id: 'unlimited', quantity_limit: 0, used_quantity: 100 },
  ];
  const ids = (status) => selectPromotions(entries, { phase: 'active', status }, now).map(x => x.promotion_id);
  assert.deepEqual(ids(''), ['current', 'exhausted', 'inactive', 'locked', 'unlimited']);
  assert.deepEqual(ids('active'), ['current', 'exhausted', 'unlimited']);
  assert.deepEqual(ids('inactive'), ['inactive', 'locked']);
  assert.equal(selectPromotions(entries, {}, now).length, entries.length);
});
