import test from "node:test";
import assert from "node:assert/strict";
import {
  getVoucherPhase,
  selectVouchers,
} from "../src/pages/Admin/Promotions/voucherList.js";
const now = Date.parse("2026-11-29T00:00:00Z");
const rows = [
  {
    voucher_id: "a",
    code: "ZZ",
    name: "Áo",
    status: "active",
    created_at: "2026-01-03",
    used_quantity: 2,
    start_date: "2026-12-01",
  },
  {
    voucher_id: "b",
    code: "AA",
    name: "Bộ",
    status: "locked",
    created_at: "2026-01-01",
    used_quantity: 9,
    start_date: "2026-12-01",
  },
  {
    voucher_id: "c",
    code: "BB",
    name: "Đầm",
    status: "active",
    created_at: "2026-01-02",
    used_quantity: 5,
    end_date: "2026-11-01",
  },
];
test("actual dates and usage determine lifecycle at boundaries", () => {
  assert.equal(getVoucherPhase(rows[0], now), "upcoming");
  assert.equal(
    getVoucherPhase({ start_date: new Date(now).toISOString() }, now),
    "active",
  );
  assert.equal(
    getVoucherPhase({ end_date: new Date(now).toISOString() }, now),
    "expired",
  );
  assert.equal(
    getVoucherPhase({ total_quantity: 10, used_quantity: 10 }, now),
    "out_of_stock",
  );
  assert.equal(
    getVoucherPhase({ max_usage: 10, used_count: 11 }, now),
    "out_of_stock",
  );
  assert.equal(
    getVoucherPhase({ total_quantity: 0, used_quantity: 100 }, now),
    "active",
  );
});
test("phase, manual tabs and search combine", () => {
  assert.deepEqual(
    selectVouchers(rows, { phase: "upcoming", status: "active" }, now).map(
      (x) => x.voucher_id,
    ),
    ["a"],
  );
  assert.deepEqual(
    selectVouchers(
      rows,
      { phase: "upcoming", status: "inactive", q: "bộ" },
      now,
    ).map((x) => x.voucher_id),
    ["b"],
  );
  assert.equal(
    selectVouchers(rows, { phase: "expired" }, now)[0].display_status,
    "expired",
  );
  assert.equal(
    selectVouchers(rows, { phase: "expired", q: "ZZ" }, now).length,
    0,
  );
});
test("default and six orders precede pagination; name ordering uses names instead of codes", () => {
  for (const [sort, ids] of Object.entries({
    default: "acb",
    newest: "acb",
    oldest: "bca",
    usage_desc: "bca",
    usage_asc: "acb",
    az: "abc",
    za: "cba",
  })) {
    const result = selectVouchers(rows, { sort }, now);
    assert.equal(result.map((x) => x.voucher_id).join(""), ids, sort);
    assert.equal(result.slice(1, 2)[0].voucher_id, ids[1]);
  }
  assert.deepEqual(
    rows.map((x) => x.voucher_id),
    ["a", "b", "c"],
  );
});

test("applying date window combines independently with manual status tabs", () => {
  const current = {
    voucher_id: "current",
    status: "active",
    start_date: new Date(now).toISOString(),
    end_date: "2026-12-01",
    total_quantity: 10,
    used_quantity: 9,
  };
  const entries = [
    current,
    { ...current, voucher_id: "locked", status: "locked" },
    { ...current, voucher_id: "inactive", status: "inactive" },
    { ...current, voucher_id: "future", start_date: "2026-11-30" },
    {
      ...current,
      voucher_id: "expired",
      end_date: new Date(now).toISOString(),
    },
    { ...current, voucher_id: "exhausted", used_quantity: 10 },
    {
      ...current,
      voucher_id: "unlimited",
      total_quantity: 0,
      used_quantity: 100,
    },
  ];
  const ids = (status) =>
    selectVouchers(entries, { phase: "active", status }, now).map(
      (x) => x.voucher_id,
    );
  assert.deepEqual(ids(""), [
    "current",
    "exhausted",
    "inactive",
    "locked",
    "unlimited",
  ]);
  assert.deepEqual(ids("active"), ["current", "exhausted", "unlimited"]);
  assert.deepEqual(ids("inactive"), ["inactive", "locked"]);
  assert.equal(selectVouchers(entries, {}, now).length, entries.length);
});
