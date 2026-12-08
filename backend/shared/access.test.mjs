import test from "node:test";
import assert from "node:assert/strict";
import { resolveAccountAccess } from "./access.mjs";

function database(roleId, status = "active") {
  const query = {
    select: () => query,
    eq: () => query,
    maybeSingle: async () => ({
      data: {
        role_id: roleId,
        status,
        roles: {
          status: "active",
          role_permissions: [
            { permissions: { name: "cart:view", status: "active" } },
            { permissions: { name: "order:update", status: "inactive" } },
          ],
        },
      },
    }),
  };
  return { from: () => query };
}

for (const roleId of [1, 2]) {
  test(`role ${roleId} can manage the shop and use customer features`, async () => {
    const access = await resolveAccountAccess(database(roleId), {
      accountId: "account",
      role: "customer",
      permissions: [],
    });
    assert.equal(access.role, roleId === 1 ? "admin" : "staff");
    for (const permission of ["permission:update", "role:update", "order:update", "order:create", "cart:add", "cart:view", "chat:reply"]) {
      assert.ok(access.permissions.includes(permission), permission);
    }
  });
}

test("customer does not inherit management permissions from an old token", async () => {
  const access = await resolveAccountAccess(database(3), {
    accountId: "account",
    role: "admin",
    permissions: ["permission:update"],
  });
  assert.equal(access.role, "customer");
  assert.deepEqual(access.permissions, ["cart:view"]);
});

test("a locked admin account is still denied", async () => {
  await assert.rejects(
    resolveAccountAccess(database(1, "inactive"), { accountId: "account" }),
    { status: 403 },
  );
});
