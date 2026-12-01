import test, { mock } from "node:test";
import assert from "node:assert/strict";
import express from "express";
import jwt from "jsonwebtoken";

process.env.JWT_ACCESS_SECRET = "test";
process.env.JWT_REFRESH_SECRET = "test";
process.env.SUPABASE_URL = "https://example.supabase.co";
process.env.SUPABASE_KEY = "test";
let permissions = ["order:view", "order:cancel"];
mock.module("../../shared/access.mjs", {
  namedExports: { resolveRemoteAccess: async () => ({ accountId: "customer", role: "customer", permissions }) },
});
mock.module("../src/configs/rabbitmq.js", {
  namedExports: { requestProductDetails: async () => [], sendOrderNotificationEvent: async () => {} },
});
const { OrderModel } = await import("../src/models/order.model.js");
const { default: router } = await import("../src/routes/order.routes.js");

test("customer order HTTP endpoints enforce access and return correct error statuses", async (t) => {
  const app = express();
  app.use(express.json(), router);
  const server = await new Promise((resolve) => {
    const instance = app.listen(0, "127.0.0.1", () => resolve(instance));
  });
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const token = jwt.sign({ accountId: "customer" }, "test", { expiresIn: "5m" });
  const request = async (path, method = "GET", auth = token) => {
    const response = await fetch(`http://127.0.0.1:${server.address().port}${path}`, {
      method, headers: auth ? { Authorization: `Bearer ${auth}` } : {},
    });
    return { status: response.status, body: await response.json() };
  };
  for (const [path, method] of [["/order-list", "GET"], ["/order/o1", "GET"], ["/order/o1/cancel", "PUT"]]) {
    await t.test(`${method} ${path}: missing, invalid and insufficient credentials`, async () => {
      assert.equal((await request(path, method, null)).status, 401);
      assert.equal((await request(path, method, "invalid")).status, 403);
      permissions = [];
      assert.equal((await request(path, method)).status, 403);
      permissions = ["order:view", "order:cancel"];
    });
  }
  await t.test("list ignores a forged accountId query parameter", async (t) => {
    t.mock.method(OrderModel, "findByAccountId", async (owner) => {
      assert.equal(owner, "customer");
      return [];
    });
    const result = await request("/order-list?accountId=other");
    assert.equal(result.status, 200);
    assert.deepEqual(result.body.data, []);
  });
  await t.test("detail and cancellation hide missing or another customer's order", async (t) => {
    t.mock.method(OrderModel, "findByIdAndAccountId", async (id, owner) => {
      assert.equal(owner, "customer");
      return null;
    });
    for (const [path, method] of [["/order/other", "GET"], ["/order/other/cancel", "PUT"]]) {
      const result = await request(path, method);
      assert.equal(result.status, 404);
      assert.equal(result.body.message, "Không tìm thấy đơn hàng!");
    }
  });
  await t.test("cancellation distinguishes rejected payment, stale status and database outage", async (t) => {
    let order = { payment_method: "bank", status: "pending" };
    t.mock.method(OrderModel, "findByIdAndAccountId", async () => {
      if (!order) throw new Error("sensitive database detail");
      return order;
    });
    assert.equal((await request("/order/o1/cancel", "PUT")).status, 400);
    order = { payment_method: "cod", status: "confirmed" };
    assert.equal((await request("/order/o1/cancel", "PUT")).status, 409);
    order = null;
    const result = await request("/order/o1/cancel", "PUT");
    assert.equal(result.status, 500);
    assert.doesNotMatch(result.body.message, /sensitive database/);
  });
});
