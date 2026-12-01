import test, { mock } from "node:test";
import assert from "node:assert/strict";

process.env.JWT_ACCESS_SECRET = "test";
process.env.JWT_REFRESH_SECRET = "test";
process.env.SUPABASE_URL = "https://example.supabase.co";
process.env.SUPABASE_KEY = "test";

let stockCalls = [];
let stockFailure = false;
mock.module("../src/configs/rabbitmq.js", {
  namedExports: {
    requestProductDetails: async (payload, queue) => {
      stockCalls.push({ payload, queue });
      return { success: !stockFailure, message: "stock unavailable" };
    },
    sendOrderNotificationEvent: async () => {},
  },
});
const { OrderModel } = await import("../src/models/order.model.js");
const cancelOrderInDatabase = OrderModel.cancelOrder;
const { supabase } = await import("../src/configs/supabase.js");
const { cancelOrder } = await import("../src/services/order.service.js");

function setup(t, overrides = {}) {
  stockCalls = [];
  stockFailure = false;
  const order = {
    order_id: "DH001", account_id: "customer", payment_method: "cod",
    status: "pending", final_amount: 400000,
    order_items: [{ variant_id: "white-m", quantity: 2 }, { variant_id: "black-l", quantity: 3 }],
    ...overrides,
  };
  t.mock.method(OrderModel, "findByIdAndAccountId", async (id, account) =>
    id === order.order_id && account === order.account_id ? structuredClone(order) : null);
  const write = t.mock.method(OrderModel, "cancelOrder", async () => {
    if (order.status !== "pending") return null;
    order.status = "cancelled";
    return structuredClone(order);
  });
  return { order, write };
}

test("TC25.3/5/6/13/16: cancel, restore each variant once, retain history and totals", async (t) => {
  const { order } = setup(t);
  const result = await cancelOrder("customer", "DH001");
  assert.equal(result.status, "cancelled");
  assert.equal(result.final_amount, 400000);
  assert.deepEqual(result.order_items, order.order_items);
  assert.deepEqual(stockCalls, [{ queue: "rpc_stock_queue", payload: {
    action: "restore", items: order.order_items,
  } }]);
  await assert.rejects(cancelOrder("customer", "DH001"), /Chờ xác nhận/);
  assert.equal(stockCalls.length, 1);
});

for (const [account, id] of [["customer", "missing"], ["other", "DH001"]]) {
  test(`TC25.7/8: reject inaccessible order ${account}/${id}`, async (t) => {
    const { write } = setup(t);
    await assert.rejects(cancelOrder(account, id), /Không tìm thấy đơn hàng!/);
    assert.equal(write.mock.callCount(), 0);
    assert.equal(stockCalls.length, 0);
  });
}
for (const method of ["bank", "sepay", "other"]) {
  test(`TC25.9–11: reject payment ${method}`, async (t) => {
    const { write } = setup(t, { payment_method: method });
    await assert.rejects(cancelOrder("customer", "DH001"), method === "other"
      ? /Phương thức thanh toán này không hỗ trợ hủy đơn hàng!/
      : /Đơn hàng thanh toán qua Ngân hàng hoặc SePay không được phép hủy!/);
    assert.equal(write.mock.callCount(), 0);
    assert.equal(stockCalls.length, 0);
  });
}
for (const status of ["confirmed", "processing", "shipping", "delivered", "completed", "cancelled"]) {
  test(`TC25.12/13: reject status ${status}`, async (t) => {
    const { write } = setup(t, { status });
    await assert.rejects(cancelOrder("customer", "DH001"), /Chờ xác nhận \(pending\)!/);
    assert.equal(write.mock.callCount(), 0);
    assert.equal(stockCalls.length, 0);
  });
}
test("TC25.14: state changes between read and write", async (t) => {
  const { order } = setup(t);
  t.mock.method(OrderModel, "cancelOrder", async () => { order.status = "confirmed"; return null; });
  await assert.rejects(cancelOrder("customer", "DH001"), /Chờ xác nhận/);
  assert.equal(stockCalls.length, 0);
});
test("concurrent cancellation restores inventory only once", async (t) => {
  setup(t);
  const results = await Promise.allSettled([cancelOrder("customer", "DH001"), cancelOrder("customer", "DH001")]);
  assert.equal(results.filter((result) => result.status === "fulfilled").length, 1);
  assert.equal(stockCalls.length, 1);
});
test("editing a pending order invalidates cancellation before stock restoration", async (t) => {
  const { order, write } = setup(t, { updated_at: "2026-12-02T00:00:00Z" });
  write.mock.mockImplementation(async (id, owner, revision) => {
    assert.equal(revision, "2026-12-02T00:00:00Z");
    order.updated_at = "2026-12-02T00:01:00Z";
    return null;
  });
  await assert.rejects(cancelOrder("customer", "DH001"), (error) =>
    error.status === 409 && /Đơn hàng đã thay đổi/.test(error.message));
  assert.equal(stockCalls.length, 0);
  assert.equal(order.status, "pending");
});
for (const method of ["findByIdAndAccountId", "cancelOrder"]) {
  test(`TC25.18/19: database failure in ${method}`, async (t) => {
    const { order } = setup(t);
    t.mock.method(OrderModel, method, async () => { throw new Error("database unavailable"); });
    await assert.rejects(cancelOrder("customer", "DH001"), /Không thể hủy đơn hàng/);
    assert.equal(order.status, "pending");
    assert.equal(stockCalls.length, 0);
  });
}
test("TC25.20: failed inventory request logs error and retains cancelled status", async (t) => {
  setup(t);
  stockFailure = true;
  const log = t.mock.method(console, "error", () => {});
  assert.equal((await cancelOrder("customer", "DH001")).status, "cancelled");
  assert.equal(log.mock.callCount(), 1);
  assert.equal(log.mock.calls[0].arguments[1].message, "stock unavailable");
  assert.equal(log.mock.calls[0].arguments[1].orderId, "DH001");
});
test("model guards ownership, COD and pending in the update itself", async (t) => {
  const filters = [];
  const query = {
    update(data) { assert.equal(data.status, "cancelled"); return this; },
    eq(key, value) { filters.push([key, value]); return this; },
    is(key, value) { filters.push([key, value]); return this; },
    select() { return this; },
    async maybeSingle() { return { data: null, error: null }; },
  };
  t.mock.method(supabase, "from", () => query);
  assert.equal(await cancelOrderInDatabase("DH001", "customer"), null);
  assert.deepEqual(filters, [["order_id", "DH001"], ["account_id", "customer"],
    ["payment_method", "cod"], ["status", "pending"], ["updated_at", null]]);
});
