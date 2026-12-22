import assert from "node:assert/strict";
import { mock, test } from "node:test";

let saved;
let account;
const model = {
  checkEmailExists: async () => [],
  checkPhoneExists: async () => [],
  findRoleByName: async (name) => ({ name, role_id: name === "staff" ? 2 : 3 }),
  insertAccount: async (data) => { account = data; },
  insertProfile: async (data) => { saved = data; },
  getProfileByAccountId: async () => saved,
  getAccountById: async () => account,
  getProfileDetailById: async () => ({ ...saved, accounts: account }),
  updateProfileByAccountId: async (_, data) => { saved = { ...saved, ...data }; },
};
mock.module("../src/models/userProfile.model.js", { namedExports: { UserProfileModel: model } });
mock.module("../src/models/account.model.js", { namedExports: { AccountModel: {
  findById: async () => account,
  updateAccountById: async (_, data) => { account = { ...account, ...data }; },
} } });
mock.module("../src/services/order-count.service.js", { namedExports: { getOrderCounts: async () => ({}) } });
mock.module("../src/services/export.service.js", { namedExports: { generateUsersExcelBuffer: async () => Buffer.alloc(0) } });
const controllers = await import("../src/controllers/user.controller.js");
const service = await import("../src/services/user.service.js");
const fields = { height: "162.5", weight: "60", bust: "90", waist: "65", hip: "95", body_shape: "Đồng hồ cát", skin_tone: "Trung bình" };
const base = { full_name: "Test", email: "test@example.com", phone: "0901234567" };
const response = () => ({ status(code) { this.code = code; return this; }, json(body) { this.body = body; return this; } });

for (const role of ["Customer", "Staff"]) {
  test(`${role}: create, read, update, clear and reject invalid measurements`, async () => {
    const res = response();
    await controllers[`handleCreate${role}`]({ body: { ...base, ...fields } }, res);
    assert.equal(res.code, 201);
    for (const [key, value] of Object.entries(fields)) {
      assert.equal(saved[key], ["body_shape", "skin_tone"].includes(key) ? value : Number(value));
    }
    const detail = await service.getProfileDetail(saved.profile_id);
    assert.equal(detail.height, 162.5);
    assert.equal(detail.skin_tone, fields.skin_tone);
    const update = response();
    await controllers.handleUpdateProfileAll({ params: { accountId: account.account_id }, body: { ...base, ...fields, height: "170.5", skin_tone: "Ngăm" } }, update);
    assert.equal(update.code, 200);
    assert.equal(saved.height, 170.5);
    assert.equal(saved.skin_tone, "Ngăm");
    await service.updateProfileAll(account.account_id, { ...base });
    assert.equal(saved.height, 170.5, "omitted values must be preserved");
    const cleared = Object.fromEntries(Object.keys(fields).map((key) => [key, ""]));
    await service.updateProfileAll(account.account_id, { ...base, ...cleared });
    for (const key of Object.keys(fields)) assert.equal(saved[key], null);
    for (const key of ["height", "weight", "bust", "waist", "hip"]) {
      for (const invalid of ["0", "-1", "abc", "Infinity"]) {
        const before = saved;
        const invalidResponse = response();
        await controllers[`handleCreate${role}`]({ body: { ...base, [key]: invalid } }, invalidResponse);
        assert.equal(invalidResponse.code, 400);
        assert.equal(saved, before, "invalid creation must not write data");
        await assert.rejects(service.updateProfileAll(account.account_id, { ...base, [key]: invalid }), { status: 400 });
      }
    }
    const emptyResponse = response();
    await controllers[`handleCreate${role}`]({ body: { ...base, ...cleared } }, emptyResponse);
    assert.equal(emptyResponse.code, 201);
    for (const key of Object.keys(fields)) assert.equal(saved[key], null);
  });
}
