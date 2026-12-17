// backend\auth-service\src\services\user.service.js
import { getOrderCounts } from "./order-count.service.js";
import bcrypt from "bcrypt";
import { ROLE_IDS, getRoleName } from "../configs/roles.js";
import { UserProfileModel } from "../models/userProfile.model.js";
import { AccountModel } from "../models/account.model.js";

const generateId = () => {
  return `${Date.now()}-${Math.random().toString(36).substring(2, 8)}`;
};

const createBadRequestError = (message) => {
  const error = new Error(message);
  error.status = 400;
  return error;
};

const BODY_NUMERIC_FIELDS = [
  { key: "height", label: "Chiều cao (height)" },
  { key: "weight", label: "Cân nặng (weight)" },
  { key: "bust", label: "Vòng ngực (bust)" },
  { key: "waist", label: "Vòng eo (waist)" },
  { key: "hip", label: "Vòng mông (hip)" },
];

const BODY_TEXT_FIELDS = ["body_shape", "skin_tone"];

const BODY_PROFILE_FIELDS = [
  "height",
  "weight",
  "body_shape",
  "bust",
  "waist",
  "hip",
  "usual_sizes",
  "skin_tone",
  "body_concerns",
];

const isUnsetString = (val) =>
  typeof val === "string" && val.trim().toLowerCase() === "undefined";

const isEmptyOrNull = (val) =>
  val === null ||
  (typeof val === "string" &&
    (val.trim() === "" || val.trim().toLowerCase() === "null"));

// Chuẩn hóa các trường số đo cơ thể & sở thích từ JSON hoặc multipart/form-data
// Trường không được truyền (undefined) sẽ giữ nguyên giá trị hiện có / mặc định trong DB
const parseBodyProfileFields = (profileData) => {
  const parsed = {};

  for (const { key, label } of BODY_NUMERIC_FIELDS) {
    const raw = profileData[key];
    if (raw === undefined || isUnsetString(raw)) continue;
    if (isEmptyOrNull(raw)) {
      parsed[key] = null;
      continue;
    }
    const num = Number(raw);
    if (!Number.isFinite(num) || num <= 0) {
      throw createBadRequestError(`${label} phải là số dương hợp lệ!`);
    }
    parsed[key] = num;
  }

  for (const key of BODY_TEXT_FIELDS) {
    const raw = profileData[key];
    if (raw === undefined || isUnsetString(raw)) continue;
    if (isEmptyOrNull(raw)) {
      parsed[key] = null;
      continue;
    }
    parsed[key] = String(raw).trim();
  }

  if (
    profileData.usual_sizes !== undefined &&
    !isUnsetString(profileData.usual_sizes)
  ) {
    const raw = profileData.usual_sizes;
    if (isEmptyOrNull(raw)) {
      parsed.usual_sizes = null;
    } else if (typeof raw === "string") {
      try {
        const jsonVal = JSON.parse(raw.trim());
        if (jsonVal !== null && typeof jsonVal !== "object") {
          throw createBadRequestError(
            "Dữ liệu usual_sizes phải là JSON object hoặc mảng hợp lệ!",
          );
        }
        parsed.usual_sizes = jsonVal;
      } catch (err) {
        if (err.status === 400) throw err;
        throw createBadRequestError("Dữ liệu usual_sizes phải là JSON hợp lệ!");
      }
    } else if (typeof raw === "object") {
      parsed.usual_sizes = raw;
    } else {
      throw createBadRequestError(
        "Dữ liệu usual_sizes phải là JSON object hoặc mảng hợp lệ!",
      );
    }
  }

  if (
    profileData.body_concerns !== undefined &&
    !isUnsetString(profileData.body_concerns)
  ) {
    const raw = profileData.body_concerns;
    if (isEmptyOrNull(raw)) {
      parsed.body_concerns = null;
    } else if (Array.isArray(raw)) {
      parsed.body_concerns = raw
        .map((item) => String(item ?? "").trim())
        .filter(Boolean);
    } else if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (trimmed.startsWith("[")) {
        try {
          const arr = JSON.parse(trimmed);
          if (!Array.isArray(arr)) {
            throw createBadRequestError(
              "Dữ liệu body_concerns phải là mảng hợp lệ!",
            );
          }
          parsed.body_concerns = arr
            .map((item) => String(item ?? "").trim())
            .filter(Boolean);
        } catch (err) {
          if (err.status === 400) throw err;
          throw createBadRequestError(
            "Dữ liệu body_concerns phải là mảng JSON hợp lệ!",
          );
        }
      } else {
        parsed.body_concerns = trimmed
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean);
      }
    } else {
      throw createBadRequestError(
        "Dữ liệu body_concerns phải là mảng chuỗi hợp lệ!",
      );
    }
  }

  return parsed;
};

const pickBodyProfileFields = (source, fallback = {}) => {
  const result = {};
  for (const key of BODY_PROFILE_FIELDS) {
    result[key] =
      source[key] !== undefined
        ? source[key]
        : fallback[key] !== undefined
          ? fallback[key]
          : null;
  }
  return result;
};

// xử lý ảnh
const uploadAvatar = async (prefix, identifier, avatarFile) => {
  const extensions = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
  };
  if (
    !avatarFile?.buffer ||
    !extensions[avatarFile.mimetype] ||
    avatarFile.buffer.length > 5 * 1024 * 1024
  ) {
    const error = new Error("Chọn ảnh JPG, PNG hoặc WebP tối đa 5 MB.");
    error.status = 400;
    throw error;
  }
  const fileExt = extensions[avatarFile.mimetype];

  // 2. Tạo tên file chuẩn hóa không dùng dấu gạch dưới theo yêu cầu cũ
  const fileName = `Avatar${prefix}${identifier}${Date.now()}.${fileExt}`;

  // 3. Tiến hành upload lên bucket 'avatars' thông qua Model
  try {
    const publicUrl = await UserProfileModel.uploadAvatarFile(
      fileName,
      avatarFile.buffer,
      avatarFile.mimetype || "image/jpeg",
    );
    return publicUrl;
  } catch (uploadError) {
    console.error(`Lỗi Supabase Storage (${prefix}):`, uploadError.message);
    throw new Error(`Lỗi Storage: ${uploadError.message}`);
  }
};

// ================== CUSTOMER =====================

// cập nhật hồ sơ thông tin khách hàng
export const updateCustomerProfile = async (
  accountId,
  profileData,
  avatarFile,
) => {
  const account = await AccountModel.findById(accountId);
  if ([ROLE_IDS.admin, ROLE_IDS.staff].includes(Number(account?.role_id))) {
    const { email, ...personalData } = profileData;
    return updateStaffProfile(accountId, personalData, avatarFile);
  }

  const { full_name, phone_number, gender, dob } = profileData;
  const bodyProfileUpdate = parseBodyProfileFields(profileData);
  let avatarUrl = null;

  // 1. LẤY GIÁ TRỊ BAN ĐẦU:
  const existingProfile =
    await UserProfileModel.getProfileByAccountId(accountId);

  if (!existingProfile) {
    throw new Error("Không tìm thấy hồ sơ người dùng hợp lệ!");
  }

  // 2. Xử lý tải ảnh lên Supabase Storage nếu có file mới được chọn
  if (avatarFile) {
    avatarUrl = await uploadAvatar("_customer", accountId, avatarFile);
  }

  // 3. XỬ LÝ LOGIC ĐỘNG: Tạo object update loại bỏ toàn bộ trường rỗng/null/undefined
  const updateData = {};
  const isValidValue = (val) =>
    val !== undefined && val !== null && String(val).trim() !== "";

  if (isValidValue(full_name)) updateData.full_name = full_name.trim();
  if (isValidValue(phone_number)) updateData.phone_number = phone_number.trim();
  if (gender !== undefined)
    updateData.gender = isValidValue(gender) ? gender : null;
  if (dob !== undefined) updateData.dob = isValidValue(dob) ? dob : null;
  if (avatarUrl) updateData.avatar_url = avatarUrl;
  Object.assign(updateData, bodyProfileUpdate);
  updateData.updated_at = new Date();

  // 4. Tiến hành cập nhật vào bảng user_profiles
  try {
    await UserProfileModel.updateProfileByAccountId(accountId, updateData);
  } catch (updateError) {
    console.error("Lỗi DB:", updateError.message);
    throw new Error("Cập nhật thất bại do lỗi hệ thống cơ sở dữ liệu!");
  }

  // 5. TRẢ VỀ GIÁ TRỊ MỚI NẾU THAY ĐỔI - NẾU KHÔNG THÌ TRẢ VỀ GIÁ TRỊ BAN ĐẦU
  const responseData = {
    full_name: updateData.full_name || existingProfile.full_name,
    phone_number: updateData.phone_number || existingProfile.phone_number,
    gender:
      updateData.gender !== undefined
        ? updateData.gender
        : existingProfile.gender,
    dob: updateData.dob !== undefined ? updateData.dob : existingProfile.dob,
    avatar_url: avatarUrl || existingProfile.avatar_url,
    ...pickBodyProfileFields(updateData, existingProfile),
  };

  return {
    message: "Cập nhật thông tin hồ sơ thành công!",
    profile: responseData,
  };
};

// lấy thông tin khách hàng
export const getCustomerProfile = async (accountId) => {
  // 1. Gọi model lấy profile bằng accountId ban đầu
  const profile = await UserProfileModel.getProfileByAccountId(accountId);
  const account = await AccountModel.findById(accountId);

  if (!profile || !account) {
    throw new Error("Không tìm thấy hồ sơ người dùng hợp lệ!");
  }

  // 2. Trả về thông tin profile tìm được
  return {
    message: "Lấy thông tin hồ sơ thành công!",
    profile: {
      profile_id: profile.profile_id,
      full_name: profile.full_name,
      email: account.email,
      phone_number: profile.phone_number,
      avatar_url: profile.avatar_url,
      gender: profile.gender,
      dob: profile.dob,
      ...pickBodyProfileFields(profile),
      role_id: account.role_id,
      ...([ROLE_IDS.admin, ROLE_IDS.staff].includes(Number(account.role_id))
        ? { identity_card: profile.identity_card, address: profile.address }
        : {}),
    },
  };
};
// ================== STAFF =====================

// lấy thông tin nhân viên
export const getStaffProfile = async (accountId) => {
  const profile = await UserProfileModel.getProfileByAccountId(accountId);
  const account = await AccountModel.findById(accountId);

  if (!profile || !account) {
    throw new Error("Không tìm thấy hồ sơ người dùng hợp lệ!");
  }

  return {
    message: "Lấy thông tin hồ sơ thành công!",
    profile: {
      profile_id: profile.profile_id,
      full_name: profile.full_name,
      email: account.email,
      phone_number: profile.phone_number,
      identity_card: profile.identity_card,
      avatar_url: profile.avatar_url,
      gender: profile.gender,
      dob: profile.dob,
      address: profile.address,
      ...pickBodyProfileFields(profile),
      status: profile.status,
      role_id: account.role_id,
    },
  };
};

// cập nhật hồ sơ thông tin nhân viên (cá nhân)
export const updateStaffProfile = async (
  accountId,
  profileData,
  avatarFile,
  clearOptional = true,
) => {
  const {
    full_name,
    email,
    phone_number,
    identity_card,
    gender,
    dob,
    address,
  } = profileData;
  const bodyProfileUpdate = parseBodyProfileFields(profileData);
  let avatarUrl = null;

  const existingProfile =
    await UserProfileModel.getProfileByAccountId(accountId);
  const existingAccount = await UserProfileModel.getAccountById(accountId);

  if (!existingProfile || !existingAccount) {
    throw new Error("Không tìm thấy hồ sơ người dùng hợp lệ!");
  }

  if (identity_card && !/^[0-9]{12}$/.test(String(identity_card).trim())) {
    const error = new Error("CCCD phải gồm 12 chữ số!");
    error.status = 400;
    throw error;
  }

  if (identity_card && identity_card.trim() !== existingProfile.identity_card) {
    const duplicateId = await UserProfileModel.checkDuplicate(
      "user_profiles",
      "identity_card",
      identity_card.trim(),
    );
    if (duplicateId && duplicateId.account_id !== accountId) {
      throw new Error("Số CMND/CCCD này đã được sử dụng!");
    }
  }

  if (phone_number && phone_number.trim() !== existingProfile.phone_number) {
    const phoneCheck = await UserProfileModel.checkPhoneExists(
      phone_number.trim(),
    );
    if (phoneCheck && phoneCheck.length > 0) {
      const isDuplicate = phoneCheck.some((p) => p.account_id !== accountId);
      if (isDuplicate) {
        throw new Error("Số điện thoại này đã được sử dụng!");
      }
    }
  }

  if (email && email.trim() !== existingAccount.email) {
    const emailCheck = await UserProfileModel.checkEmailExists(email.trim());
    if (emailCheck && emailCheck.length > 0) {
      const isDuplicate = emailCheck.some((a) => a.account_id !== accountId);
      if (isDuplicate) {
        throw new Error("Email này đã được sử dụng!");
      }
    }
  }

  if (avatarFile) {
    avatarUrl = await uploadAvatar(
      `_${getRoleName(existingAccount.role_id)}`,
      accountId,
      avatarFile,
    );
  }

  const updateData = {};
  const accountUpdateData = {};
  const isValidValue = (val) =>
    val !== undefined && val !== null && String(val).trim() !== "";

  if (isValidValue(full_name)) updateData.full_name = full_name.trim();
  if (isValidValue(phone_number)) {
    updateData.phone_number = phone_number.trim();
  }
  if (isValidValue(identity_card))
    updateData.identity_card = identity_card.trim();
  if (isValidValue(gender)) updateData.gender = gender;
  if (isValidValue(dob)) updateData.dob = dob;
  if (isValidValue(address)) updateData.address = address.trim();
  if (avatarUrl) updateData.avatar_url = avatarUrl;
  Object.assign(updateData, bodyProfileUpdate);
  updateData.updated_at = new Date();

  if (isValidValue(email)) accountUpdateData.email = email.trim();
  if (clearOptional) {
    for (const key of ["identity_card", "gender", "dob", "address"]) {
      if (profileData[key] !== undefined && !isValidValue(profileData[key])) {
        updateData[key] = null;
      }
    }
  }

  if (
    Object.keys(updateData).length > 1 ||
    Object.keys(accountUpdateData).length > 0
  ) {
    try {
      if (Object.keys(updateData).length > 1) {
        await UserProfileModel.updateProfileByAccountId(accountId, updateData);
      }
      if (Object.keys(accountUpdateData).length > 0) {
        await AccountModel.updateAccountById(accountId, accountUpdateData);
      }
    } catch (updateError) {
      console.error("Lỗi DB:", updateError.message);
      throw new Error("Cập nhật thất bại do lỗi hệ thống cơ sở dữ liệu!");
    }
  }

  const responseData = {
    full_name: updateData.full_name || existingProfile.full_name,
    email: accountUpdateData.email || existingAccount.email,
    phone_number: updateData.phone_number || existingProfile.phone_number,
    identity_card:
      updateData.identity_card !== undefined
        ? updateData.identity_card
        : existingProfile.identity_card,
    gender:
      updateData.gender !== undefined
        ? updateData.gender
        : existingProfile.gender,
    dob: updateData.dob !== undefined ? updateData.dob : existingProfile.dob,
    address:
      updateData.address !== undefined
        ? updateData.address
        : existingProfile.address,
    avatar_url: avatarUrl || existingProfile.avatar_url,
    ...pickBodyProfileFields(updateData, existingProfile),
  };

  return {
    message: "Cập nhật thông tin cá nhân thành công!",
    profile: responseData,
  };
};

// ================== ADMIN =====================

// thêm nhân viên
export const createStaff = (staffData, avatarFile) => {
  return createAdminAccount(staffData, avatarFile, "staff");
};

// Thêm khách hàng
export const createCustomer = (customerData, avatarFile) => {
  return createAdminAccount(customerData, avatarFile, "customer");
};

// Tạo tài khoản và hồ sơ với vai trò do endpoint quyết định.
const createAdminAccount = async (profileData, avatarFile, roleName) => {
  validateAdminProfile(profileData);
  const bodyProfile = parseBodyProfileFields(profileData);
  const { email, phone, full_name, identity_card, gender, dob, address } =
    profileData;
  let avatarUrl = null;

  const now = new Date().toISOString();

  // 1. Kiểm tra Email đã tồn tại chưa
  const emailCheck = await UserProfileModel.checkEmailExists(email);

  // Nếu có dữ liệu trả về (mảng không rỗng) -> Email đã tồn tại
  if (emailCheck && emailCheck.length > 0) {
    throw new Error("Email này đã được sử dụng!");
  }

  // 2. Kiểm tra Số điện thoại đã tồn tại chưa
  const phoneCheck = await UserProfileModel.checkPhoneExists(phone);

  // Nếu có dữ liệu trả về (mảng không rỗng) -> Số điện thoại đã tồn tại
  if (phoneCheck && phoneCheck.length > 0) {
    throw new Error("Số điện thoại này đã được sử dụng!");
  }

  if (identity_card) {
    const existingProfile = await UserProfileModel.checkDuplicate(
      "user_profiles",
      "identity_card",
      identity_card.trim(),
    );

    if (existingProfile) {
      throw new Error("Số CMND/CCCD này đã tồn tại trên hệ thống!");
    }
  }

  // Tải ảnh đại diện lên Supabase Storage nếu Admin có chọn file ảnh
  if (avatarFile) {
    avatarUrl = await uploadAvatar(`_${roleName}`, Date.now(), avatarFile);
  }

  // 2. Tìm vai trò từ DB để lấy đúng role_id
  let roleData;
  try {
    roleData = await UserProfileModel.findRoleByName(roleName);
  } catch (roleError) {
    throw new Error(`Hệ thống chưa cấu hình vai trò "${roleName}"!`);
  }

  // 3. Tạo mật khẩu mặc định bằng chính số điện thoại và mã hóa Bcrypt
  const hashedPassword = await bcrypt.hash(phone.trim(), 10);
  const accountId = "acc-" + generateId();

  // 4. BƯỚC 1: Tạo tài khoản trong bảng accounts trước
  try {
    await UserProfileModel.insertAccount({
      account_id: accountId,
      email: email.trim(),
      password: hashedPassword,
      role_id: roleData.role_id,
      role_name: roleData.name,
      status: "active",
      created_at: now,
      updated_at: now,
    });
  } catch (accError) {
    console.error("Lỗi insert accounts:", accError.message);
    throw new Error(`Lỗi khi tạo tài khoản: ${accError.message}`);
  }

  // 5. BƯỚC 2: Tạo hồ sơ thông tin chi tiết trong bảng user_profiles
  const profileId = "user-" + generateId();
  try {
    await UserProfileModel.insertProfile({
      profile_id: profileId,
      account_id: accountId,
      ...bodyProfile,
      full_name: full_name ? full_name.trim() : null,
      phone_number: phone.trim(),
      identity_card: identity_card ? identity_card.trim() : null,
      avatar_url: avatarUrl,
      dob: dob || null,
      address: address ? address.trim() : null,
      gender: gender,
      status: "active",
      created_at: now,
      updated_at: now,
    });
  } catch (profileError) {
    console.error("Lỗi insert user_profiles:", profileError.message);
    throw new Error(
      `Tạo tài khoản thành công nhưng lỗi tạo hồ sơ: ${profileError.message}`,
    );
  }

  return {
    accountId,
    profileId,
    email,
    role_name: roleData.name,
  };
};

// lấy danh sách hồ sơ người dùng
export const getProfileList = async (page, limit) => {
  // 1. Đếm tổng số bản ghi hiện có trong DB trước bằng cơ chế head: true (tối ưu hóa tốc độ đếm)
  let totalItems = 0;
  try {
    totalItems = await UserProfileModel.countProfiles();
  } catch (countError) {
    console.error("Lỗi DB khi đếm số lượng profile:", countError.message);
    throw new Error(`Lỗi hệ thống cơ sở dữ liệu: ${countError.message}`);
  }

  const from = (page - 1) * limit;
  const to = from + limit - 1;

  // Nếu vị trí bắt đầu vượt quá tổng số bản ghi, trả về mảng rỗng ngay, không gọi .range() tránh sập lỗi 500
  if (from >= totalItems || totalItems === 0) {
    return {
      profiles: [],
      totalItems: totalItems,
    };
  }

  // 2. TIẾN HÀNH LẤY DỮ LIỆU
  let profiles = [];
  try {
    profiles = await UserProfileModel.getProfilesInRange(from, to);
  } catch (error) {
    console.error("Lỗi DB khi lấy danh sách profile:", error.message);
    throw new Error(`Lỗi hệ thống cơ sở dữ liệu: ${error.message}`);
  }

  // Chuẩn hóa cấu trúc dữ liệu trả về giống cấp cũ
  const formattedProfiles = (profiles || []).map((item) => ({
    profile_id: item.profile_id,
    account_id: item.account_id,
    name: item.full_name,
    phone: item.phone_number,
    identity_card: item.identity_card,
    email: item.accounts ? item.accounts.email : null,
    status: item.accounts ? item.accounts.status : null,
    role_id: item.accounts ? item.accounts.role_id : null,
    role_name: getRoleName(item.accounts?.role_id),
  }));

  return {
    profiles: formattedProfiles,
    totalItems: totalItems,
  };
};

// lấy thông tin chi tiết hồ sơ
export const getProfileDetail = async (profileId) => {
  const profile = await UserProfileModel.getProfileDetailById(profileId);

  // Nếu không tìm thấy hoặc có lỗi
  if (!profile) {
    throw new Error("Không tìm thấy thông tin hồ sơ người dùng hợp lệ!");
  }

  const formattedDetail = {
    profile_id: profile.profile_id,
    account_id: profile.account_id,
    full_name: profile.full_name,
    identity_card: profile.identity_card,
    avatar_url: profile.avatar_url,
    gender: profile.gender,
    dob: profile.dob,
    address: profile.address,
    ...pickBodyProfileFields(profile),
    status: profile.accounts?.status || profile.status,

    email: profile.accounts ? profile.accounts.email : null,
    phone: profile.phone_number,
    role_id: profile.accounts ? profile.accounts.role_id : null,
    role_name: getRoleName(profile.accounts?.role_id),
  };

  return formattedDetail;
};

// cập nhật thông tin tối ưu đồng bộ 2 bảng accounts và user_profiles
export const updateAccount = async (accountId, { email, phone, status }) => {
  const accountUpdateData = {};
  const profileUpdateData = {};

  // 1. Gom dữ liệu cập nhật cho bảng accounts
  if (email) accountUpdateData.email = email; // <-- ĐÃ BỔ SUNG EMAIL VÀO ĐÂY
  if (status) accountUpdateData.status = status;

  // 2. Gom dữ liệu cập nhật đồng bộ cho bảng user_profiles
  if (phone) profileUpdateData.phone_number = phone;
  if (status) profileUpdateData.status = status;

  // 3. Thực thi cập nhật song song vào Database
  const updatePromises = [];

  if (Object.keys(accountUpdateData).length > 0) {
    updatePromises.push(
      AccountModel.updateAccountById(accountId, accountUpdateData),
    );
  }
  if (Object.keys(profileUpdateData).length > 0) {
    updatePromises.push(
      UserProfileModel.updateProfileByAccountId(accountId, profileUpdateData),
    );
  }

  if (updatePromises.length > 0) {
    await Promise.all(updatePromises);
  }

  // 4. Lấy lại dữ liệu mới nhất để phản hồi cho client
  const updatedAccount = await UserProfileModel.getAccountById(accountId);

  return {
    message: "Cập nhật thông tin tài khoản và hồ sơ thành công!",
    account: updatedAccount,
  };
};

// lấy danh sách account
export const getAccountList = async (page = 1, limit = 10) => {
  // Đảm bảo page và limit là số nguyên dương
  const pageNum = Math.max(1, parseInt(page));
  const limitNum = Math.max(1, parseInt(limit));

  const from = (pageNum - 1) * limitNum;
  const to = from + limitNum - 1;

  const [totalItems, accounts] = await Promise.all([
    AccountModel.countAccounts(),
    AccountModel.getAccountsInRange(from, to),
  ]);

  // Tính toán tổng số trang
  const totalPages = Math.ceil(totalItems / limitNum);

  return {
    accounts: accounts.map((account) => ({
      ...account,
      role_name: getRoleName(account.role_id),
    })),
    pagination: {
      currentPage: pageNum,
      limit: limitNum,
      totalItems,
      totalPages,
    },
  };
};

// thay đổ mật khẩu
export const changePassword = async (accountId, oldPassword, newPassword) => {
  if (!oldPassword || !newPassword) {
    throw new Error("Vui lòng cung cấp đầy đủ mật khẩu cũ và mới!");
  }

  // Lấy thông tin tài khoản hiện tại
  const account = await AccountModel.findById(accountId);
  if (!account) {
    throw new Error("Không tìm thấy tài khoản!");
  }

  // So sánh mật khẩu cũ
  const isMatch = await bcrypt.compare(oldPassword, account.password);
  if (!isMatch) {
    throw new Error("Mật khẩu cũ không chính xác!");
  }

  // 1. Mã hóa mật khẩu mới bằng bcrypt
  const saltRounds = 10;
  const hashedNewPassword = await bcrypt.hash(newPassword, saltRounds);

  // 2. Chỉ gọi DUY NHẤT lớp Model để cập nhật xuống DB (Không viết lệnh supabase tại đây nữa)
  await AccountModel.updateAccountById(accountId, {
    password: hashedNewPassword,
  });

  return { message: "Đổi mật khẩu mới thành công!" };
};

// Thay đổi trạng thái tài khoản (Toggle active <-> inactive)
export const toggleAccountStatus = async (accountId) => {
  // 1. Kiểm tra tài khoản có tồn tại hay không
  const account = await AccountModel.findById(accountId);
  if (!account) {
    throw { status: 404, message: "Tài khoản không tồn tại trên hệ thống!" };
  }

  // 2. Chuyển đổi trạng thái (active <-> inactive)
  const currentStatus = account.status || "active";
  const newStatus = currentStatus === "active" ? "inactive" : "active";

  // 3. Cập nhật đồng bộ trạng thái mới sang cả bảng accounts và user_profiles
  const updatePromises = [
    AccountModel.updateAccountById(accountId, { status: newStatus }),
    UserProfileModel.updateProfileByAccountId(accountId, { status: newStatus }),
  ];

  await Promise.all(updatePromises);

  // 4. Lấy lại dữ liệu mới nhất kèm thông tin trạng thái mới để phản hồi
  const updatedAccount = await UserProfileModel.getAccountById(accountId);

  return {
    account_id: accountId,
    status: newStatus,
    account: updatedAccount,
  };
};

// Lọc và sắp xếp người dùng trước khi phân trang
export const getAdminUsers = async (
  {
    role,
    q = "",
    status = "",
    sort = "newest",
    page = 1,
    limit = 12,
    include_order_counts = true,
  },
  exportAll = false,
  authorization,
) => {
  if (!["customer", "staff"].includes(role)) {
    const error = new Error("Vai trò không hợp lệ!");
    error.status = 400;
    throw error;
  }
  if (!["", "active", "inactive"].includes(status)) {
    const error = new Error("Trạng thái không hợp lệ!");
    error.status = 400;
    throw error;
  }
  const allowedSorts = [
    "newest",
    "oldest",
    "az",
    "za",
    ...(role === "customer" ? ["orders_asc", "orders_desc"] : []),
  ];
  if (!allowedSorts.includes(sort)) {
    const error = new Error("Sắp xếp không hợp lệ!");
    error.status = 400;
    throw error;
  }
  page = Number(page);
  limit = Number(limit);
  if (
    !Number.isInteger(page) ||
    page < 1 ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 100
  ) {
    const error = new Error("Phân trang không hợp lệ!");
    error.status = 400;
    throw error;
  }
  const [profiles, counts] = await Promise.all([
    UserProfileModel.getAdminProfiles(ROLE_IDS[role]),
    role === "customer" &&
    (![false, "false"].includes(include_order_counts) ||
      sort.startsWith("orders_"))
      ? getOrderCounts(authorization)
      : {},
  ]);
  const query = normalizeSearchValue(q).trim();
  const phoneQuery = query.replace(/\D/g, "");
  const users = profiles
    .map(({ accounts, ...profile }) => ({
      ...profile,
      ...accounts,
      role_name: getRoleName(accounts.role_id),
      order_count: counts[profile.account_id] || 0,
    }))
    .filter(
      (user) =>
        (!status || user.status === status) &&
        (!query ||
          [user.full_name, user.email, user.phone_number].some((value) =>
            normalizeSearchValue(value).includes(query),
          ) ||
          (phoneQuery.length >= 3 &&
            String(user.phone_number || "").includes(phoneQuery))),
    );
  sortAdminUsers(users, sort);

  const total_items = users.length;
  const total_pages = Math.ceil(total_items / limit);
  page = Math.min(page, total_pages || 1);
  return {
    users: exportAll ? users : users.slice((page - 1) * limit, page * limit),
    pagination: { page, limit, total_items, total_pages },
  };
};

// Cập nhật hồ sơ khách hàng hoặc nhân viên từ trang quản trị
export const updateProfileAll = async (
  accountId,
  data,
  avatarFile,
  currentAccountId,
) => {
  validateAdminProfile(data);
  const account = await AccountModel.findById(accountId);
  if (
    !account ||
    (![ROLE_IDS.customer, ROLE_IDS.staff].includes(Number(account.role_id)) &&
      !(
        accountId === currentAccountId &&
        Number(account.role_id) === ROLE_IDS.admin
      ))
  ) {
    throw new Error("Không tìm thấy người dùng hợp lệ!");
  }

  return updateStaffProfile(
    accountId,
    { ...data, phone_number: data.phone },
    avatarFile,
    true,
  );
};

// Kiểm tra thông tin hồ sơ trước khi lưu
const validateAdminProfile = (data) => {
  const invalid = (message) => {
    const error = new Error(message);
    error.status = 400;
    throw error;
  };
  if (!String(data.full_name || "").trim()) invalid("Vui lòng nhập họ tên!");
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(data.email || "").trim())) {
    invalid("Email không hợp lệ!");
  }
  if (!/^0[0-9]{9}$/.test(String(data.phone || "").trim())) {
    invalid("Số điện thoại phải gồm 10 chữ số, bắt đầu bằng 0!");
  }
  if (data.identity_card && !/^[0-9]{12}$/.test(data.identity_card.trim())) {
    invalid("CCCD phải gồm 12 chữ số!");
  }
  if (data.gender && !["Nam", "Nữ", "Khác"].includes(data.gender)) {
    invalid("Giới tính không hợp lệ!");
  }
  if (
    data.dob &&
    (!/^\d{4}-\d{2}-\d{2}$/.test(data.dob) ||
      !Number.isFinite(Date.parse(data.dob)) ||
      new Date(data.dob).toISOString().slice(0, 10) !== data.dob ||
      Date.parse(data.dob) > Date.now())
  ) {
    invalid("Ngày sinh không hợp lệ!");
  }
};

// Chuẩn hóa từ khóa tìm kiếm tiếng Việt
const normalizeSearchValue = (value) => {
  return String(value || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .toLowerCase();
};

// Sắp xếp tên tiếng Việt, ngày tham gia hoặc tổng đơn hàng
const sortAdminUsers = (users, sort) => {
  const collator = new Intl.Collator("vi", { sensitivity: "base" });
  const getGivenName = (fullName) => {
    return String(fullName || "")
      .trim()
      .split(/\s+/)
      .at(-1);
  };

  users.sort((firstUser, secondUser) => {
    let result;

    if (sort === "az" || sort === "za") {
      result =
        collator.compare(
          getGivenName(firstUser.full_name),
          getGivenName(secondUser.full_name),
        ) ||
        collator.compare(firstUser.full_name || "", secondUser.full_name || "");
      if (sort === "za") result *= -1;
    } else if (sort === "orders_asc" || sort === "orders_desc") {
      result =
        (firstUser.order_count - secondUser.order_count) *
        (sort === "orders_desc" ? -1 : 1);
    } else {
      result =
        (new Date(firstUser.created_at || 0) -
          new Date(secondUser.created_at || 0)) *
        (sort === "newest" ? -1 : 1);
    }

    return result || firstUser.profile_id.localeCompare(secondUser.profile_id);
  });
};
