// frontend\src\pages\Account\Profile\components\InfoPanel.jsx
import { useEffect, useRef, useState } from "react";
import { toast } from "react-toastify";
import { saveUser } from "../../../../utils/auth";
import { updateProfile } from "../../../../services/user.service";
import Address from "../../../../components/common/Address";
import defaultAvatar from "../../../../assets/images/default-avatar.png";
import DatePicker from "../../../../components/common/DatePicker";

const BODY_NUMERIC_FIELDS = [
  {
    name: "height",
    label: "Chiều cao",
    unit: "cm",
    placeholder: "Nhập chiều cao (cm)",
  },
  {
    name: "weight",
    label: "Cân nặng",
    unit: "kg",
    placeholder: "Nhập cân nặng (kg)",
  },
  {
    name: "bust",
    label: "Vòng ngực",
    unit: "cm",
    placeholder: "Nhập vòng ngực (cm)",
  },
  {
    name: "waist",
    label: "Vòng eo",
    unit: "cm",
    placeholder: "Nhập vòng eo (cm)",
  },
  {
    name: "hip",
    label: "Vòng mông",
    unit: "cm",
    placeholder: "Nhập vòng mông (cm)",
  },
];

const BODY_SHAPE_OPTIONS = [
  "Đồng hồ cát",
  "Quả lê",
  "Quả táo",
  "Hình chữ nhật",
  "Tam giác ngược",
];

const SKIN_TONE_OPTIONS = [
  "Trắng sáng",
  "Trắng hồng",
  "Trung bình",
  "Vàng ấm",
  "Ngăm",
];

const toInputString = (value) =>
  value !== undefined && value !== null ? String(value) : "";

export default function InfoPanel({ profile, setProfile }) {
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({
    full_name: "",
    email: "",
    phone_number: "",
    gender: "",
    dob: "",
    identity_card: "",
    address: "",
    height: "",
    weight: "",
    body_shape: "",
    bust: "",
    waist: "",
    hip: "",
    skin_tone: "",
  });
  const isStaff = [1, 2].includes(Number(profile?.role_id));
  const [errors, setErrors] = useState({});
  const [avatarFile, setAvatarFile] = useState(null);
  const [avatarPreview, setAvatarPreview] = useState(defaultAvatar);
  const [openDropdown, setOpenDropdown] = useState(null);
  const genderRef = useRef(null);
  const bodyShapeRef = useRef(null);
  const skinToneRef = useRef(null);
  const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  const phoneRegex = /^0\d{9}$/;
  const getRoleName = (roleId) => {
    switch (Number(roleId)) {
      case 1:
        return "Chủ cửa hàng";
      case 2:
        return "Nhân viên";
      case 3:
        return "Khách hàng";
      default:
        return "Không xác định";
    }
  };
  const today = new Date();

  const minDate = new Date(
    today.getFullYear() - 100,
    today.getMonth(),
    today.getDate(),
  );

  const handleChange = (e) => {
    const { name } = e.target;
    let { value } = e.target;

    if (name === "phone_number") {
      value = value.replace(/\D/g, "").slice(0, 10);
    }

    setForm((prev) => ({
      ...prev,
      [name]: value,
    }));

    setErrors((prev) => ({
      ...prev,
      [name]: "",
    }));
  };

  const handleSelectField = (field, value) => {
    setForm((prev) => ({
      ...prev,
      [field]: value,
    }));

    setOpenDropdown(null);
  };

  const handleAvatarChange = (e) => {
    const file = e.target.files[0];
    if (!file) return;
    setAvatarFile(file);
    setAvatarPreview(URL.createObjectURL(file));
  };

  const resetForm = () => {
    if (!profile) return;

    setForm({
      full_name: profile.full_name || "",
      email: profile.email || "",
      phone_number: profile.phone_number || "",
      gender: profile.gender || "",
      dob: profile.dob || "",
      identity_card: profile.identity_card || "",
      address: profile.address || "",
      height: toInputString(profile.height),
      weight: toInputString(profile.weight),
      body_shape: profile.body_shape || "",
      bust: toInputString(profile.bust),
      waist: toInputString(profile.waist),
      hip: toInputString(profile.hip),
      skin_tone: profile.skin_tone || "",
    });
    setAvatarPreview(profile?.avatar_url || defaultAvatar);
    setAvatarFile(null);
  };

  const normalizeFullName = (fullName) => {
    return fullName
      .trim()
      .replace(/\s+/g, " ")
      .toLowerCase()
      .split(" ")
      .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
      .join(" ");
  };

  const validate = () => {
    const trimmedName = form.full_name.trim();
    const trimmedPhone = form.phone_number.trim();
    const newErrors = {};

    // Họ tên
    if (!trimmedName) {
      newErrors.full_name = "Vui lòng nhập họ tên";
    } else if (trimmedName.length < 2) {
      newErrors.full_name = "Họ tên phải từ 2 ký tự trở lên";
    } else if (trimmedName.length > 100) {
      newErrors.full_name = "Họ tên không được vượt quá 100 ký tự";
    } else if (!/[a-zA-ZÀ-ỹ]/.test(trimmedName)) {
      newErrors.full_name = "Họ tên không hợp lệ";
    }

    // SĐT
    if (!trimmedPhone) {
      newErrors.phone_number = "Vui lòng nhập số điện thoại";
    } else if (!phoneRegex.test(trimmedPhone)) {
      newErrors.phone_number = "Số điện thoại không hợp lệ";
    }

    if (
      isStaff &&
      form.identity_card.trim() &&
      !/^[0-9]{12}$/.test(form.identity_card.trim())
    ) {
      newErrors.identity_card = "CCCD phải gồm 12 chữ số";
    }

    for (const { name, label } of BODY_NUMERIC_FIELDS) {
      const raw = toInputString(form[name]).trim();
      if (!raw) continue;
      const num = Number(raw);
      if (!Number.isFinite(num) || num <= 0) {
        newErrors[name] = `${label} phải là số dương hợp lệ`;
      }
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSave = async (e) => {
    e.preventDefault();

    if (!validate()) return;

    try {
      const data = new FormData();
      data.append("full_name", normalizeFullName(form.full_name));
      data.append("phone_number", form.phone_number.trim());
      data.append("gender", form.gender);
      data.append("dob", form.dob);
      data.append("height", toInputString(form.height).trim());
      data.append("weight", toInputString(form.weight).trim());
      data.append("body_shape", form.body_shape);
      data.append("bust", toInputString(form.bust).trim());
      data.append("waist", toInputString(form.waist).trim());
      data.append("hip", toInputString(form.hip).trim());
      data.append("skin_tone", form.skin_tone);
      if (isStaff) {
        data.append("identity_card", form.identity_card.trim());
        data.append("address", form.address.trim());
      }
      if (avatarFile) {
        data.append("avatar_url", avatarFile);
      }
      const res = await updateProfile(data);
      setProfile({
        ...profile,
        ...res.data.profile,
        email: profile.email,
      });
      saveUser({
        ...profile,
        ...res.data.profile,
        email: profile.email,
      });
      toast.success(res.data.message);
      setErrors({});
      setEditing(false);
      setAvatarFile(null);
    } catch (err) {
      toast.error(err.response?.data?.message || "Cập nhật thất bại");
    }
  };

  const formatDate = (date) => {
    if (!date) return "";
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  };

  // Hiển thị SĐT theo XXXX.XXX.XXX, giữ nguyên giá trị nhập.
  const displayPhone = (phone) =>
    String(phone || "").replace(/^(\d{4})(\d{3})(\d{3})$/, "$1.$2.$3");

  const displayDate = (date) => {
    if (!date) return "";
    const d = new Date(date);
    const day = String(d.getDate()).padStart(2, "0");
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const year = d.getFullYear();
    return `${day}/${month}/${year}`;
  };

  const parseDate = (value) => {
    if (!value) return null;
    const date = new Date(value);
    return isNaN(date.getTime()) ? null : date;
  };

  const [previousProfile, setPreviousProfile] = useState(null);
  if (previousProfile !== profile) {
    setPreviousProfile(profile);
    resetForm();
  }

  // Đóng dropdown khi click ra ngoài
  useEffect(() => {
    const handleClickOutside = (e) => {
      const refs = [genderRef, bodyShapeRef, skinToneRef];
      const clickedInside = refs.some(
        (ref) => ref.current && ref.current.contains(e.target),
      );
      if (!clickedInside) {
        setOpenDropdown(null);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, []);

  const Empty = () => (
    <span style={{ color: "#ced4da", fontStyle: "italic", fontSize: 14 }}>
      Chưa cập nhật
    </span>
  );

  return (
    <>
      <h5 className="page-panel-title">THÔNG TIN TÀI KHOẢN</h5>

      {/* ── HERO ── */}
      <div className="info-hero">
        <div className="info-avatar-wrap">
          <img
            src={avatarPreview}
            alt=""
            className="info-avatar"
            onError={(e) => {
              e.currentTarget.onerror = null;
              e.currentTarget.src = defaultAvatar;
            }}
          />
          {editing && (
            <>
              <input
                id="avatar-upload"
                hidden
                type="file"
                accept="image/*"
                onChange={handleAvatarChange}
              />
              <label
                htmlFor="avatar-upload"
                className="info-avatar-edit"
                title="Đổi ảnh"
              >
                <i className="bi bi-camera-fill" />
              </label>
            </>
          )}
        </div>
        <div>
          <p className="info-hero-name">{profile?.full_name || "—"}</p>
          <p className="info-hero-email">{profile?.email}</p>
          <span className="info-hero-role">
            <i className="bi bi-person-check" />
            {getRoleName(profile?.role_id)}
          </span>
        </div>
      </div>

      <form onSubmit={handleSave} noValidate>
        <div className="info-grid">
          {/* Họ tên */}
          <div className="info-field">
            <span className="info-field-label">
              Họ tên{editing && <span className="text-danger ms-1">*</span>}
            </span>
            <div className="info-field-val">
              {editing ? (
                <>
                  <input
                    name="full_name"
                    placeholder="Nhập họ tên"
                    className={`form-control ${errors.full_name ? "is-invalid" : ""}`}
                    value={form.full_name}
                    onChange={handleChange}
                    maxLength={100}
                    autoComplete="name"
                    required
                    onBlur={() => {
                      if (form.full_name.trim()) {
                        setForm((prev) => ({
                          ...prev,
                          full_name: normalizeFullName(prev.full_name),
                        }));
                      }
                    }}
                  />
                  {errors.full_name && (
                    <div className="invalid-feedback d-block">
                      {errors.full_name}
                    </div>
                  )}
                </>
              ) : (
                <span>{form.full_name || <Empty />}</span>
              )}
            </div>
          </div>

          {/* Email */}
          <div className="info-field">
            <span className="info-field-label">Email</span>
            <div className="info-field-val">
              {editing ? (
                <>
                  <input
                    placeholder="Địa chỉ email"
                    className={`form-control ${errors.email ? "is-invalid" : ""}`}
                    value={form.email}
                    disabled
                  />
                  {errors.email && (
                    <div className="invalid-feedback d-block">
                      {errors.email}
                    </div>
                  )}
                </>
              ) : (
                <span>{form.email || <Empty />}</span>
              )}
            </div>
          </div>

          {/* Số điện thoại */}
          <div className="info-field">
            <span className="info-field-label">
              Số điện thoại
              {editing && <span className="text-danger ms-1">*</span>}
            </span>
            <div className="info-field-val">
              {editing ? (
                <>
                  <input
                    name="phone_number"
                    placeholder="Nhập số điện thoại"
                    className={`form-control ${errors.phone_number ? "is-invalid" : ""}`}
                    value={form.phone_number}
                    onChange={handleChange}
                    maxLength={10}
                    autoComplete="tel"
                    required
                  />
                  {errors.phone_number && (
                    <div className="invalid-feedback d-block">
                      {errors.phone_number}
                    </div>
                  )}
                </>
              ) : (
                <span>{displayPhone(form.phone_number) || <Empty />}</span>
              )}
            </div>
          </div>

          {/* Giới tính */}
          <div className="info-field">
            <span className="info-field-label">Giới tính</span>
            <div className="info-field-val">
              {editing ? (
                <div className="dropdown w-100" ref={genderRef}>
                  <button
                    type="button"
                    className="form-control text-start d-flex justify-content-between align-items-center"
                    onClick={() =>
                      setOpenDropdown((prev) =>
                        prev === "gender" ? null : "gender",
                      )
                    }
                  >
                    <span>{form.gender || "-- Chưa cập nhật --"}</span>
                    <i
                      className={`bi ${openDropdown === "gender" ? "bi-caret-up" : "bi-caret-down"}`}
                    />
                  </button>

                  {openDropdown === "gender" && (
                    <ul className="dropdown-menu show w-100 mt-1 shadow-sm">
                      <li>
                        <button
                          type="button"
                          className="dropdown-item fw-normal"
                          onClick={() => handleSelectField("gender", "")}
                        >
                          -- Chưa cập nhật --
                        </button>
                      </li>
                      <li>
                        <button
                          type="button"
                          className="dropdown-item fw-normal"
                          onClick={() => handleSelectField("gender", "Nam")}
                        >
                          Nam
                        </button>
                      </li>
                      <li>
                        <button
                          type="button"
                          className="dropdown-item fw-normal"
                          onClick={() => handleSelectField("gender", "Nữ")}
                        >
                          Nữ
                        </button>
                      </li>
                      <li>
                        <button
                          type="button"
                          className="dropdown-item fw-normal"
                          onClick={() => handleSelectField("gender", "Khác")}
                        >
                          Khác
                        </button>
                      </li>
                    </ul>
                  )}
                </div>
              ) : (
                <span>{form.gender || <Empty />}</span>
              )}
            </div>
          </div>

          {/* Ngày sinh */}
          <div className="info-field">
            <span className="info-field-label">Ngày sinh</span>
            <div className="info-field-val">
              {editing ? (
                <DatePicker
                  selected={parseDate(form.dob)}
                  onChange={(date) =>
                    setForm((prev) => ({
                      ...prev,
                      dob: date ? formatDate(date) : "",
                    }))
                  }
                  placeholderText="Chọn ngày sinh"
                  className="form-control"
                  minDate={minDate}
                  maxDate={new Date()}
                />
              ) : (
                <span>{form.dob ? displayDate(form.dob) : <Empty />}</span>
              )}
            </div>
          </div>
          {isStaff && (
            <>
              <div className="info-field">
                <span className="info-field-label">CCCD</span>
                <div className="info-field-val">
                  {editing ? (
                    <>
                      <input
                        name="identity_card"
                        placeholder="Nhập CCCD"
                        className={`form-control ${errors.identity_card ? "is-invalid" : ""}`}
                        value={form.identity_card}
                        onChange={handleChange}
                        inputMode="numeric"
                        maxLength={12}
                      />
                      {errors.identity_card && (
                        <div className="invalid-feedback d-block">
                          {errors.identity_card}
                        </div>
                      )}
                    </>
                  ) : (
                    <span>{form.identity_card || <Empty />}</span>
                  )}
                </div>
              </div>
              <div className="info-field full pt-0">
                <h5 className="page-panel-title my-3 pb-0">ĐỊA CHỈ</h5>
                <div className="info-field-val">
                  {editing ? (
                    <Address
                      optional
                      initialAddress={profile?.address || ""}
                      onChange={(address) => {
                        setForm((prev) => ({ ...prev, address }));
                      }}
                    />
                  ) : (
                    <span>{form.address || <Empty />}</span>
                  )}
                </div>
              </div>
            </>
          )}
        </div>

        <h5 className="page-panel-title my-3 pb-0">THÔNG TIN VÓC DÁNG</h5>

        <div className="info-grid">
          {BODY_NUMERIC_FIELDS.map(({ name, label, unit, placeholder }) => (
            <div className="info-field" key={name}>
              <span className="info-field-label">{label}</span>
              <div className="info-field-val">
                {editing ? (
                  <>
                    <div className="input-group flex-nowrap">
                      <input
                        type="number"
                        step="0.1"
                        min="0"
                        name={name}
                        placeholder={placeholder}
                        className={`form-control ${errors[name] ? "is-invalid" : ""}`}
                        value={form[name]}
                        onChange={handleChange}
                      />
                      <span className="input-group-text text-muted">{unit}</span>
                    </div>
                    {errors[name] && (
                      <div className="invalid-feedback d-block">
                        {errors[name]}
                      </div>
                    )}
                  </>
                ) : (
                  <span>
                    {form[name] ? `${form[name]} ${unit}` : <Empty />}
                  </span>
                )}
              </div>
            </div>
          ))}

          {/* Dáng người */}
          <div className="info-field">
            <span className="info-field-label">Dáng người</span>
            <div className="info-field-val">
              {editing ? (
                <div className="dropdown w-100" ref={bodyShapeRef}>
                  <button
                    type="button"
                    className="form-control text-start d-flex justify-content-between align-items-center"
                    onClick={() =>
                      setOpenDropdown((prev) =>
                        prev === "body_shape" ? null : "body_shape",
                      )
                    }
                  >
                    <span>{form.body_shape || "-- Chưa cập nhật --"}</span>
                    <i
                      className={`bi ${openDropdown === "body_shape" ? "bi-caret-up" : "bi-caret-down"}`}
                    />
                  </button>

                  {openDropdown === "body_shape" && (
                    <ul className="dropdown-menu show w-100 mt-1 shadow-sm">
                      <li>
                        <button
                          type="button"
                          className="dropdown-item fw-normal"
                          onClick={() => handleSelectField("body_shape", "")}
                        >
                          -- Chưa cập nhật --
                        </button>
                      </li>
                      {BODY_SHAPE_OPTIONS.map((option) => (
                        <li key={option}>
                          <button
                            type="button"
                            className="dropdown-item fw-normal"
                            onClick={() =>
                              handleSelectField("body_shape", option)
                            }
                          >
                            {option}
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : (
                <span>{form.body_shape || <Empty />}</span>
              )}
            </div>
          </div>

          {/* Tông da */}
          <div className="info-field">
            <span className="info-field-label">Tông da</span>
            <div className="info-field-val">
              {editing ? (
                <div className="dropdown w-100" ref={skinToneRef}>
                  <button
                    type="button"
                    className="form-control text-start d-flex justify-content-between align-items-center"
                    onClick={() =>
                      setOpenDropdown((prev) =>
                        prev === "skin_tone" ? null : "skin_tone",
                      )
                    }
                  >
                    <span>{form.skin_tone || "-- Chưa cập nhật --"}</span>
                    <i
                      className={`bi ${openDropdown === "skin_tone" ? "bi-caret-up" : "bi-caret-down"}`}
                    />
                  </button>

                  {openDropdown === "skin_tone" && (
                    <ul className="dropdown-menu show w-100 mt-1 shadow-sm">
                      <li>
                        <button
                          type="button"
                          className="dropdown-item fw-normal"
                          onClick={() => handleSelectField("skin_tone", "")}
                        >
                          -- Chưa cập nhật --
                        </button>
                      </li>
                      {SKIN_TONE_OPTIONS.map((option) => (
                        <li key={option}>
                          <button
                            type="button"
                            className="dropdown-item fw-normal"
                            onClick={() =>
                              handleSelectField("skin_tone", option)
                            }
                          >
                            {option}
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : (
                <span>{form.skin_tone || <Empty />}</span>
              )}
            </div>
          </div>
        </div>

        {/* ── ACTIONS ── */}
        <div className="info-actions">
          {editing ? (
            <>
              <button
                type="submit"
                className="form-btn btn btn-dark fw-semibold px-4"
              >
                <i className="bi bi-check2 me-1" /> Lưu thay đổi
              </button>
              <button
                type="button"
                className="form-btn form-btn-cancel btn btn-outline-dark fw-semibold px-4"
                onClick={() => {
                  resetForm();
                  setErrors({});
                  setEditing(false);
                }}
              >
                Huỷ
              </button>
            </>
          ) : (
            <button
              type="button"
              className="form-btn btn btn-dark fw-semibold px-4"
              onClick={(e) => {
                e.preventDefault(); // Chặn hành vi submit mặc định nếu có
                e.stopPropagation(); // Chặn sự kiện nổi bọt lên thẻ div cha
                setEditing(true);
              }}
            >
              <i className="bi bi-pencil-square me-1" /> Chỉnh sửa thông tin
            </button>
          )}
        </div>
      </form>
    </>
  );
}
