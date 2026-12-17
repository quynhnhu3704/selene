import EmptyValue from "../../components/EmptyValue";
import ConnectionErrorState from "../../components/ConnectionErrorState";
import {
  isConnectionError,
  handleAdminError,
} from "../../../../utils/connectionError";
import AdminSaveButton from "../../components/AdminSaveButton";
import AdminImageUpload from "../../components/AdminImageUpload";
import { useEffect, useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { toast } from "react-toastify";
import Loading from "../../../../components/common/Loading";
import ProductImage from "../../../../components/common/ProductImage";
import {
  createAdminCategory,
  getAdminCategoryDetail,
  updateAdminCategory,
} from "../../../../services/category.service";

export default function CategoryPage({ create = false, readOnly = false }) {
  const { categoryId } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const base = "/admin/danh-muc";
  const requestedReturn = params.get("returnUrl");
  const back =
    requestedReturn === base || requestedReturn?.startsWith(base + "?")
      ? requestedReturn
      : base;
  const title = create
    ? "Thêm danh mục"
    : readOnly
      ? "Chi tiết danh mục"
      : "Chỉnh sửa danh mục";
  const [form, setForm] = useState({
    name: "",
    description: "",
    image_url: "",
  });
  const [image, setImage] = useState(null);
  const [preview, setPreview] = useState("");
  const [loading, setLoading] = useState(!create);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [connectionError, setConnectionError] = useState(false);
  const [revision, setRevision] = useState(0);

  // Prepare request state before committing a changed route/filter.
  const requestKey = JSON.stringify([create, categoryId, revision]);
  const [previousRequestKey, setPreviousRequestKey] = useState(requestKey);
  if (previousRequestKey !== requestKey) {
    setPreviousRequestKey(requestKey);
    setConnectionError(false);
    setLoading(!create);
    setError("");
  }

  useEffect(() => {
    if (create) return;
    let isCurrentRequest = true;
    getAdminCategoryDetail(categoryId)
      .then((res) => {
        if (isCurrentRequest) setForm(res.data);
      })
      .catch((err) => {
        if (isCurrentRequest) setConnectionError(isConnectionError(err));
        if (isCurrentRequest)
          setError(handleAdminError(err, "Không thể tải danh mục!"));
      })
      .finally(() => {
        if (isCurrentRequest) setLoading(false);
      });
    return () => {
      isCurrentRequest = false;
    };
  }, [create, categoryId, revision]);

  useEffect(() => {
    if (preview) return () => URL.revokeObjectURL(preview);
  }, [preview]);

  const handleImageChange = (event) => {
    const file = event.target.files[0];
    if (
      file &&
      (file.size > 5 * 1024 * 1024 ||
        !["image/jpeg", "image/png", "image/webp", "image/gif"].includes(
          file.type,
        ))
    ) {
      toast.error("Chọn ảnh JPG, PNG, WEBP hoặc GIF tối đa 5 MB.");
      event.target.value = "";
      setImage(null);
      setPreview("");
      return;
    }
    setImage(file || null);
    setPreview(file ? URL.createObjectURL(file) : "");
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (saving || readOnly) return;
    if (!form.name.trim()) {
      toast.error("Vui lòng nhập tên danh mục!");
      return;
    }
    try {
      setSaving(true);
      const data = new FormData();
      data.append("name", form.name.trim());
      data.append("description", (form.description || "").trim());
      if (image) data.append("image", image);
      const res = create
        ? await createAdminCategory(data)
        : await updateAdminCategory(categoryId, data);
      toast.success(res.message);
      navigate(back);
    } catch (err) {
      toast.error(handleAdminError(err, "Không thể lưu danh mục!"));
    } finally {
      setSaving(false);
    }
  };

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
              form="category-form"
              disabled={loading || error !== ""}
              saving={saving}
            >
              {create ? "Thêm mới" : "Lưu thay đổi"}
            </AdminSaveButton>
          )}
        </div>
      </div>
      {loading ? (
        <div
          className="d-flex align-items-center justify-content-center"
          style={{ minHeight: "60vh" }}
        >
          <Loading text="Đang tải danh mục..." />
        </div>
      ) : error === null ? null : error ? (
        connectionError ? (
          <ConnectionErrorState
            message={error}
            onRetry={() => setRevision((value) => value + 1)}
          />
        ) : (
          <div className="alert alert-danger">{error}</div>
        )
      ) : (
        <form
          id="category-form"
          className={readOnly ? "adm-detail-info" : undefined}
          onSubmit={handleSubmit}
        >
          <fieldset disabled={saving}>
            <div className="row g-4">
              <div className="col-md-4">
                <section className="edit-section">
                  <h2 className="edit-section-title">Ảnh danh mục</h2>
                  <ProductImage
                    src={preview || form.image_url}
                    alt="Ảnh danh mục"
                    className="edit-main-img mb-3"
                  />
                  {!readOnly && (
                    <>
                      <AdminImageUpload
                        id="category-image"
                        hasImage={Boolean(image || form.image_url)}
                        accept="image/jpeg,image/png,image/webp,image/gif"
                        onChange={handleImageChange}
                      />
                      <div
                        className="adm-sub mt-3 mb-0 py-0"
                        style={{ color: "#871b1b" }}
                      >
                        (*) Tối đa 5 MB. Tải lên ảnh mới để thay thế ảnh hiện
                        tại.
                      </div>
                    </>
                  )}
                </section>
              </div>
              <div className="col-md-8">
                <section className="edit-section">
                  <h2 className="edit-section-title">Thông tin danh mục</h2>
                  <div className="mb-4">
                    <label
                      htmlFor={readOnly ? undefined : "category-name"}
                      className="form-label"
                    >
                      Tên danh mục{" "}
                      {!readOnly && <span className="text-danger">*</span>}
                    </label>
                    {readOnly ? (
                      <div className="text-break">{form.name || <EmptyValue />}</div>
                    ) : (
                      <input
                        id="category-name"
                        className="form-control"
                        required
                        maxLength={80}
                        placeholder="Nhập tên danh mục"
                        value={form.name}
                        onChange={(e) =>
                          setForm((prev) => ({ ...prev, name: e.target.value }))
                        }
                      />
                    )}
                  </div>
                  <label
                    htmlFor={readOnly ? undefined : "category-description"}
                    className="form-label"
                  >
                    Mô tả
                  </label>
                  {readOnly ? (
                    <div
                      className="text-break"
                      style={{ whiteSpace: "pre-wrap" }}
                    >
                      {form.description || <EmptyValue />}
                    </div>
                  ) : (
                    <textarea
                      id="category-description"
                      className="form-control"
                      rows={5}
                      placeholder="Nhập mô tả danh mục..."
                      value={form.description || ""}
                      onChange={(e) =>
                        setForm((prev) => ({
                          ...prev,
                          description: e.target.value,
                        }))
                      }
                    />
                  )}
                </section>
              </div>
            </div>
          </fieldset>
        </form>
      )}
    </>
  );
}
