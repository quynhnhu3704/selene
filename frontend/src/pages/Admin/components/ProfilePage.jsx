import ConnectionErrorState from "./ConnectionErrorState";
import {
  isConnectionError,
  handleAdminError,
} from "../../../utils/connectionError";
import AdminSaveButton from "./AdminSaveButton";
// frontend/src/pages/Admin/components/ProfilePage.jsx
import { useEffect, useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { toast } from "react-toastify";
import ProfileForm from "./ProfileForm";
import Loading from "../../../components/common/Loading";
import {
  createAdminCustomer,
  createAdminStaff,
  getAdminUserDetail,
  updateAdminUser,
} from "../../../services/user.service";

export default function ProfilePage({
  role,
  create = false,
  readOnly = false,
}) {
  const { profileId } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const base = role === "staff" ? "/admin/nhan-vien" : "/admin/khach-hang";
  const requestedReturn = params.get("returnUrl");
  const back =
    requestedReturn === base || requestedReturn?.startsWith(base + "?")
      ? requestedReturn
      : base;
  const title = `${create ? "Thêm" : readOnly ? "Chi tiết" : "Chỉnh sửa"} ${role === "staff" ? "nhân viên" : "khách hàng"}`;
  const [profile, setProfile] = useState({
    full_name: "",
    email: "",
    phone: "",
    dob: "",
    gender: "",
    address: "",
    identity_card: "",
    height: "",
    weight: "",
    bust: "",
    waist: "",
    hip: "",
    body_shape: "",
    skin_tone: "",
  });
  const [avatar, setAvatar] = useState(null);
  const [loading, setLoading] = useState(!create);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [connectionError, setConnectionError] = useState(false);
  const [revision, setRevision] = useState(0);

  const requestKey = JSON.stringify([create, profileId, role, revision]);
  const [previousRequestKey, setPreviousRequestKey] = useState(requestKey);
  if (previousRequestKey !== requestKey) {
    setPreviousRequestKey(requestKey);
    setLoading(!create);
    setError("");
    setConnectionError(false);
  }

  // Tải hồ sơ cần xem hoặc chỉnh sửa
  useEffect(() => {
    if (create) return;
    let isCurrentRequest = true;
    getAdminUserDetail(profileId)
      .then(({ data }) => {
        if (!isCurrentRequest) return;
        if (
          role === "staff"
            ? ![1, 2].includes(Number(data.data.role_id))
            : Number(data.data.role_id) !== 3
        ) {
          setError("Người dùng không thuộc danh sách này.");
          return;
        }
        setProfile({
          ...data.data,
          gender:
            { male: "Nam", female: "Nữ", other: "Khác" }[data.data.gender] ||
            data.data.gender ||
            "",
        });
      })
      .catch((err) => {
        if (isCurrentRequest) setConnectionError(isConnectionError(err));
        if (isCurrentRequest)
          setError(handleAdminError(err, "Không thể tải hồ sơ!"));
      })
      .finally(() => {
        if (isCurrentRequest) setLoading(false);
      });
    return () => {
      isCurrentRequest = false;
    };
  }, [create, profileId, role, revision]);

  // Gửi thông tin hồ sơ
  const handleSubmit = async (event) => {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    try {
      const data = new FormData();
      [
        "full_name",
        "email",
        "phone",
        "dob",
        "gender",
        "address",
        "identity_card",
        "height",
        "weight",
        "bust",
        "waist",
        "hip",
        "body_shape",
        "skin_tone",
      ].forEach((key) => {
        data.append(key, String(profile[key] ?? "").trim());
      });
      if (avatar) data.append("avatar_url", avatar);
      const result = create
        ? await (role === "staff" ? createAdminStaff : createAdminCustomer)(
            data,
          )
        : await updateAdminUser(profile.account_id, data);
      toast.success(result.data.message || "Lưu thành công!");
      navigate(back);
    } catch (err) {
      toast.error(handleAdminError(err, "Không thể lưu hồ sơ!"));
    } finally {
      setSaving(false);
    }
  };
  if (loading)
    return (
      <div
        className="d-flex align-items-center justify-content-center"
        style={{ minHeight: "60vh" }}
      >
        <Loading text="Đang tải hồ sơ..." />
        <Helmet>
          <title>{`${title} | Selene`}</title>
        </Helmet>
      </div>
    );
  if (error !== "")
    return (
      <>
        <Helmet>
          <title>{`${title} | Selene`}</title>
        </Helmet>
        {connectionError ? (
          <ConnectionErrorState
            message={error}
            onRetry={() => setRevision((value) => value + 1)}
          />
        ) : (
          error && <div className="alert alert-danger">{error}</div>
        )}
        <Link to={back}>Quay lại danh sách</Link>
      </>
    );
  return (
    <>
      <Helmet>
        <title>{`${title} | Selene`}</title>
      </Helmet>
      <div className="adm-form-head adm-page-head">
        <div className="adm-page-title">{title}</div>
        <div className="d-flex flex-wrap gap-2">
          <Link className="form-btn btn btn-outline-dark" to={back}>
            <i className="bi bi-arrow-left me-2" />
            Quay lại
          </Link>
          {!readOnly && (
            <AdminSaveButton
              type="submit"
              form="admin-profile-form"
              saving={saving}
            >
              {create ? "Thêm mới" : "Lưu thay đổi"}
            </AdminSaveButton>
          )}
        </div>
      </div>
      <ProfileForm
        profile={profile}
        setProfile={setProfile}
        setAvatar={setAvatar}
        avatar={avatar}
        saving={saving}
        readOnly={readOnly}
        create={create}
        role={role}
        handleSubmit={handleSubmit}
      />
    </>
  );
}
