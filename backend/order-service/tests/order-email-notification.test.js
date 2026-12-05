import test, { mock } from "node:test";
import assert from "node:assert/strict";

process.env.JWT_ACCESS_SECRET = "test";
process.env.JWT_REFRESH_SECRET = "test";
process.env.SUPABASE_URL = "https://example.supabase.co";
process.env.SUPABASE_KEY = "test";

const notifications = [];
let failReserve = false;

mock.module("../src/configs/rabbitmq.js", {
  namedExports: {
    requestProductDetails: async () => [
      {
        variant_id: "v1",
        product_id: "p1",
        product_name: "Test Dress",
        size: "M",
        color: "Đỏ",
        original_price: 200000,
        discount_price: 150000,
        stock_quantity: 10,
      },
    ],
    sendOrderNotificationEvent: async (payload) => {
      notifications.push(payload);
    },
  },
});

mock.module("../src/services/stock.service.js", {
  namedExports: {
    reserveStock: async () => {
      if (failReserve) throw new Error("stock failed");
    },
    restoreStock: async () => {},
  },
});

const { OrderModel } = await import("../src/models/order.model.js");
const { CartModel } = await import("../src/models/cart.model.js");
const {
  createOrder,
  createOrderForAdmin,
  confirmSePayPayment,
  markOrderAsPaid,
  updateOrderForAdmin,
} = await import("../src/services/order.service.js");

function resetState() {
  notifications.length = 0;
  failReserve = false;
}

test("createOrder sends notification only for cod, not bank or sepay", async (t) => {
  resetState();
  t.mock.method(CartModel, "findByAccountId", async () => ({ cart_id: "c1" }));
  t.mock.method(CartModel, "getCartItems", async () => [
    { cart_item_id: "ci1", variant_id: "v1", quantity: 2 },
  ]);
  t.mock.method(CartModel, "removeCartItems", async () => {});
  t.mock.method(CartModel, "deleteCart", async () => {});
  t.mock.method(OrderModel, "createOrder", async (data) => data);
  t.mock.method(OrderModel, "createOrderItems", async () => {});

  const baseInput = {
    recipient_name: "Nguyen Van A",
    recipient_phone: "0901234567",
    recipient_address: "123 Le Loi",
    cart_item_ids: ["ci1"],
  };

  await createOrder("acc-1", { ...baseInput, payment_method: "cod" });
  assert.equal(notifications.length, 1);
  assert.equal(notifications[0].paymentMethod, "cod");
  assert.equal(notifications[0].accountId, "acc-1");
  assert.equal(notifications[0].items.length, 1);

  await createOrder("acc-1", { ...baseInput, payment_method: "bank" });
  await createOrder("acc-1", { ...baseInput, payment_method: "sepay" });
  assert.equal(notifications.length, 1);
});

test("createOrderForAdmin sends notification with items only for cod, not bank or sepay", async (t) => {
  resetState();
  t.mock.method(OrderModel, "createOrder", async (data) => data);
  t.mock.method(OrderModel, "createOrderItems", async () => {});
  t.mock.method(globalThis, "fetch", async () => ({
    ok: true,
    json: async () => ({
      data: { account_id: "acc-2", role_name: "customer", status: "active" },
    }),
  }));

  const baseInput = {
    account_id: "acc-2",
    profile_id: "prof-2",
    recipient_name: "Tran Thi B",
    recipient_phone: "0912345678",
    recipient_address: "456 Nguyen Hue",
    shipping_fee: 0,
    total_discount_price: 0,
    order_items: [{ variant_id: "v1", quantity: 1 }],
  };

  await createOrderForAdmin({ ...baseInput, payment_method: "cod" }, "Bearer x");
  assert.equal(notifications.length, 1);
  assert.equal(notifications[0].paymentMethod, "cod");
  assert.equal(notifications[0].accountId, "acc-2");
  assert.equal(notifications[0].items.length, 1);

  await createOrderForAdmin({ ...baseInput, payment_method: "bank" }, "Bearer x");
  await createOrderForAdmin({ ...baseInput, payment_method: "sepay" }, "Bearer x");
  assert.equal(notifications.length, 1);
});

test("confirmSePayPayment sends notification with items only when transitioning unpaid -> paid", async (t) => {
  resetState();
  const baseOrder = {
    order_id: "ord-1",
    order_code: "HD123",
    account_id: "acc-3",
    recipient_name: "Le C",
    recipient_phone: "0923456789",
    recipient_address: "789 Tran Hung Dao",
    total_original_price: 150000,
    total_discount_price: 0,
    shipping_fee: 0,
    final_amount: 150000,
    payment_method: "sepay",
    payment_status: "unpaid",
  };
  const items = [{ order_item_id: "oi1", product_name: "Test Dress", quantity: 1, unit_price: 150000 }];

  t.mock.method(OrderModel, "findByOrderCode", async () => ({ ...baseOrder }));
  t.mock.method(OrderModel, "markSePayPaymentAsPaid", async () => ({
    ...baseOrder,
    payment_status: "paid",
  }));
  t.mock.method(OrderModel, "findById", async () => ({
    ...baseOrder,
    payment_status: "paid",
    order_items: items,
  }));

  await confirmSePayPayment({ orderCode: "HD123", transferAmount: 150000 });
  assert.equal(notifications.length, 1);
  assert.equal(notifications[0].orderCode, "HD123");
  assert.deepEqual(notifications[0].items, items);

  // Already paid -> 0 new notifications
  t.mock.method(OrderModel, "findByOrderCode", async () => ({
    ...baseOrder,
    payment_status: "paid",
  }));
  await confirmSePayPayment({ orderCode: "HD123", transferAmount: 150000 });
  assert.equal(notifications.length, 1);

  // markSePayPaymentAsPaid returns null (race condition) -> 0 new notifications
  t.mock.method(OrderModel, "findByOrderCode", async () => ({ ...baseOrder }));
  t.mock.method(OrderModel, "markSePayPaymentAsPaid", async () => null);
  await confirmSePayPayment({ orderCode: "HD123", transferAmount: 150000 });
  assert.equal(notifications.length, 1);
});

test("markOrderAsPaid sends notification for bank/sepay on transition, not cod or already paid", async (t) => {
  resetState();
  const items = [{ order_item_id: "oi1", product_name: "Test Dress", quantity: 1, unit_price: 150000 }];
  let currentOrder = {
    order_id: "ord-2",
    order_code: "HD456",
    account_id: "acc-4",
    payment_method: "bank",
    payment_status: "unpaid",
    final_amount: 150000,
    order_items: items,
  };

  t.mock.method(OrderModel, "findById", async () => currentOrder);
  t.mock.method(OrderModel, "markPaymentAsPaid", async () =>
    currentOrder.payment_status === "paid"
      ? null
      : { ...currentOrder, payment_status: "paid" },
  );

  await markOrderAsPaid("ord-2");
  assert.equal(notifications.length, 1);
  assert.equal(notifications[0].paymentMethod, "bank");
  assert.deepEqual(notifications[0].items, items);

  // Already paid -> 0 new notifications
  currentOrder = { ...currentOrder, payment_status: "paid" };
  await markOrderAsPaid("ord-2");
  assert.equal(notifications.length, 1);

  // COD -> 0 new notifications
  currentOrder = { ...currentOrder, payment_method: "cod", payment_status: "unpaid" };
  await markOrderAsPaid("ord-2");
  assert.equal(notifications.length, 1);
});

test("updateOrderForAdmin sends notification for bank/sepay when payment_status changes unpaid -> paid", async (t) => {
  resetState();
  const items = [{ order_item_id: "oi1", variant_id: "v1", quantity: 1, unit_price: 150000 }];
  let existingOrder = {
    order_id: "ord-3",
    order_code: "HD789",
    account_id: "acc-5",
    status: "unpaid",
    payment_method: "bank",
    payment_status: "unpaid",
    updated_at: "v1",
    total_original_price: 150000,
    total_discount_price: 0,
    shipping_fee: 0,
    order_items: items,
  };

  t.mock.method(OrderModel, "findById", async () => structuredClone(existingOrder));
  t.mock.method(OrderModel, "updateForAdmin", async (old, changes) => ({
    ...old,
    ...changes,
    updated_at: "v2",
  }));
  t.mock.method(OrderModel, "updateItemsForAdmin", async () => {});

  // unpaid -> paid for bank: sends 1 notification
  await updateOrderForAdmin(
    "ord-3",
    { updated_at: "v1", payment_status: "paid" },
    "admin",
  );
  assert.equal(notifications.length, 1);
  assert.equal(notifications[0].orderCode, "HD789");

  // Already paid -> 0 new notifications
  existingOrder = { ...existingOrder, payment_status: "paid" };
  await updateOrderForAdmin(
    "ord-3",
    { updated_at: "v1", status: "confirmed" },
    "admin",
  );
  assert.equal(notifications.length, 1);

  // COD unpaid -> paid -> 0 new notifications
  existingOrder = { ...existingOrder, payment_method: "cod", payment_status: "unpaid" };
  await updateOrderForAdmin(
    "ord-3",
    { updated_at: "v1", payment_status: "paid" },
    "admin",
  );
  assert.equal(notifications.length, 1);

  // Failed stock reservation rollback -> 0 new notifications
  existingOrder = { ...existingOrder, payment_method: "sepay", payment_status: "unpaid" };
  failReserve = true;
  await assert.rejects(
    updateOrderForAdmin(
      "ord-3",
      {
        updated_at: "v1",
        payment_status: "paid",
        order_items: [{ order_item_id: "oi1", quantity: 2, unit_price: 150000 }],
      },
      "admin",
    ),
    /stock failed/,
  );
  assert.equal(notifications.length, 1);
});
