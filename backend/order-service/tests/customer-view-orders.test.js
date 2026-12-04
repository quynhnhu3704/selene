import test, { mock } from "node:test";
import assert from "node:assert/strict";

process.env.JWT_ACCESS_SECRET = "test";
process.env.JWT_REFRESH_SECRET = "test";
process.env.SUPABASE_URL = "https://example.supabase.co";
process.env.SUPABASE_KEY = "test";
mock.module("../src/configs/rabbitmq.js", {
  namedExports: {
    requestProductDetails: async () => [{ variant_id: "v1", image_url: "product.jpg" }],
    sendOrderNotificationEvent: async () => {},
  },
});
const { OrderModel } = await import("../src/models/order.model.js");
const { supabase } = await import("../src/configs/supabase.js");
const { getOrdersByAccountId, getOrderById } = await import("../src/services/order.service.js");
const findOrdersInDatabase = OrderModel.findByAccountId;

test("history loads all database pages and never returns a partial list on query failure", async (t) => {
  const ranges = [];
  let fail = false;
  const query = {
    select() { return this; }, eq() { return this; }, order() { return this; },
    async range(from, to) {
      ranges.push([from, to]);
      return from === 0
        ? { data: [{ order_id: "new" }], count: 2 }
        : fail ? { error: new Error("database unavailable") }
          : { data: [{ order_id: "old" }], count: 2 };
    },
  };
  t.mock.method(supabase, "from", () => query);
  assert.deepEqual(await findOrdersInDatabase("customer"), [{ order_id: "new" }, { order_id: "old" }]);
  assert.deepEqual(ranges, [[0, 499], [1, 500]]);
  fail = true;
  await assert.rejects(findOrdersInDatabase("customer"), /database unavailable/);
});

test("TC23.2/3: list query filters authenticated owner and sorts newest first", async (t) => {
  const calls = [];
  const query = {
    select() { return this; },
    eq(...args) { calls.push(args); return this; },
    order(...args) { calls.push(args); return this; },
    async range() { return { data: [], error: null }; },
  };
  t.mock.method(supabase, "from", () => query);
  assert.deepEqual(await OrderModel.findByAccountId("customer"), []);
  assert.deepEqual(calls, [["account_id", "customer"], ["created_at", { ascending: false }], ["order_id", { ascending: false }]]);
});

test("TC23.1/4/16/17: fresh list retains quantities, totals and payment updates", async (t) => {
  const order = { order_id: "o1", status: "unpaid", payment_method: "sepay", payment_status: "unpaid",
    final_amount: 600000, total_discount_price: 100000,
    order_items: [{ variant_id: "v1", quantity: 2 }, { variant_id: "v2", quantity: 1 }] };
  t.mock.method(OrderModel, "findByAccountId", async (accountId) => {
    assert.equal(accountId, "customer");
    return [structuredClone(order)];
  });
  const [first] = await getOrdersByAccountId("customer");
  assert.equal(first.order_items.reduce((sum, item) => sum + item.quantity, 0), 3);
  assert.equal(first.final_amount, 600000);
  assert.equal(first.total_discount_price, 100000);
  assert.equal(first.order_items[0].image_url, "product.jpg");
  order.status = "confirmed";
  order.payment_status = "paid";
  const [latest] = await getOrdersByAccountId("customer");
  assert.equal(latest.status, "confirmed");
  assert.equal(latest.payment_status, "paid");
});

test("TC23.5: account without orders returns empty list", async (t) => {
  t.mock.method(OrderModel, "findByAccountId", async () => []);
  assert.deepEqual(await getOrdersByAccountId("customer"), []);
});

test("TC23.18/19: database failure propagates instead of appearing as empty history", async (t) => {
  t.mock.method(OrderModel, "findByAccountId", async () => { throw new Error("database unavailable"); });
  await assert.rejects(getOrdersByAccountId("customer"), /Không thể lấy danh sách đơn hàng!/);
});

test("detail uses authenticated owner and returns current order without creating another", async (t) => {
  t.mock.method(OrderModel, "findByIdAndAccountId", async (id, owner) => {
    if (id !== "o1" || owner !== "customer") return null;
    return { order_id: id, status: "shipping", payment_status: "paid", order_items: [] };
  });
  assert.equal((await getOrderById("customer", "o1")).status, "shipping");
  await assert.rejects(getOrderById("other", "o1"), /Không tìm thấy đơn hàng!/);
  await assert.rejects(getOrderById("customer", "missing"), /Không tìm thấy đơn hàng!/);
});
