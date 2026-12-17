import EmptyValue from "../../components/EmptyValue";
import PermissionDenied from "../../components/PermissionDenied";
import ConnectionErrorState from "../../components/ConnectionErrorState";
import {
  isConnectionError,
  handleAdminError,
} from "../../../../utils/connectionError";
import MoneyInput from "../../components/MoneyInput";
import AdminSaveButton from "../../components/AdminSaveButton";
import Address from "../../../../components/common/Address";
// frontend/src/pages/Admin/Orders/pages/Detail.jsx
import { useEffect, useState } from "react";
import AdminSelect from "../../components/AdminSelect";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { toast } from "react-toastify";
import Loading from "../../../../components/common/Loading";
import {
  getAdminOrderDetail,
  updateAdminOrder,
} from "../../../../services/order.service";
import { getUser } from "../../../../utils/auth";
import { formatPhone } from "../../../../utils/formatPhone";
import defaultImage from "../../../../assets/images/default-product.png";
import {
  ORDER_STATUSES,
  PAYMENT_METHODS,
  PAYMENT_STATUSES,
  getOrderStatus,
  fmtVND,
  formatDate,
} from "../constants";

export default function OrderDetail({ readOnly = false }) {
  const { orderId } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const requestedReturn = params.get("returnUrl");
  const base = "/admin/don-hang";
  const back =
    requestedReturn === base || requestedReturn?.startsWith(base + "?")
      ? requestedReturn
      : base;
  const user = getUser();
  const isOwner = ["admin", "staff"].includes(user?.role);
  const canEdit =
    ["admin", "staff"].includes(user?.role);
  const editInformation = !readOnly && isOwner && canEdit;
  const [order, setOrder] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [connectionError, setConnectionError] = useState(false);
  const [revision, setRevision] = useState(0);
  const title = `${readOnly ? "Chi tiết" : "Chỉnh sửa"} đơn hàng`;

  // Prepare request state before committing a changed route/filter.
  const requestKey = JSON.stringify([orderId, readOnly, revision]);
  const [previousRequestKey, setPreviousRequestKey] = useState(requestKey);
  if (previousRequestKey !== requestKey) {
    setPreviousRequestKey(requestKey);
    setConnectionError(false);
    setLoading(true);
    setError("");
  }

  useEffect(() => {
    let isCurrentRequest = true;
    getAdminOrderDetail(orderId)
      .then(({ data }) => {
        if (isCurrentRequest)
          setOrder({
            ...data,
            status: data.status === "cancel" ? "cancelled" : data.status,
          });
      })
      .catch((err) => {
        if (isCurrentRequest) setConnectionError(isConnectionError(err));
        if (isCurrentRequest)
          setError(
            handleAdminError(err, "Không thể tải chi tiết đơn hàng!"),
          );
      })
      .finally(() => {
        if (isCurrentRequest) setLoading(false);
      });
    return () => {
      isCurrentRequest = false;
    };
  }, [orderId, readOnly, revision]);

  const changeField = (key, value) =>
    setOrder((previous) => ({ ...previous, [key]: value }));

  const changeItem = (itemId, key, value) => {
    setOrder((previous) => ({
      ...previous,
      order_items: previous.order_items.map((item) =>
        item.order_item_id === itemId ? { ...item, [key]: value } : item,
      ),
    }));
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (saving || readOnly || !canEdit) return;
    const data = { status: order.status, updated_at: order.updated_at };
    if (isOwner) {
      [
        "recipient_name",
        "recipient_phone",
        "recipient_address",
        "payment_method",
        "payment_status",
        "total_discount_price",
        "shipping_fee",
      ].forEach((key) => {
        data[key] = order[key];
      });
      data.order_items = (order.order_items || []).map((item) => ({
        order_item_id: item.order_item_id,
        quantity: item.quantity,
        unit_price: item.unit_price,
      }));
    }
    setSaving(true);
    try {
      const result = await updateAdminOrder(orderId, data);
      toast.success(result.message || "Cập nhật đơn hàng thành công!");
      navigate(back);
    } catch (err) {
      toast.error(handleAdminError(err, "Không thể cập nhật đơn hàng!"));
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
        <Loading text="Đang tải đơn hàng..." />
        <Helmet>
          <title>{`${title} | Selene`}</title>
        </Helmet>
      </div>
    );
  if (error && connectionError)
    return (
      <>
        <Helmet>
          <title>{`${title} | Selene`}</title>
        </Helmet>
        <ConnectionErrorState
          message={error}
          onRetry={() => setRevision((value) => value + 1)}
        />
      </>
    );
  if (!readOnly && !canEdit) return <PermissionDenied />;
  if (error || !order)
    return (
      <>
        <Helmet>
          <title>{`${title} | Selene`}</title>
        </Helmet>
        {error && <div className="alert alert-danger">{error}</div>}
        <Link to={back}>Quay lại danh sách</Link>
      </>
    );

  const state = getOrderStatus(order.status);
  const subtotal = editInformation
    ? (order.order_items || []).reduce(
        (sum, item) =>
          sum + Number(item.quantity || 0) * Number(item.unit_price || 0),
        0,
      )
    : Number(order.total_original_price || 0);
  const total =
    subtotal -
    Number(order.total_discount_price || 0) +
    Number(order.shipping_fee || 0);
  const fields = [
    ["recipient_name", "Khách hàng / Người nhận", "text"],
    ["recipient_phone", "Số điện thoại", "tel"],
    ["recipient_address", "Địa chỉ nhận hàng", "text"],
  ];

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
          {!readOnly ? (
            <AdminSaveButton
              type="submit"
              form="edit-order-form"
              saving={saving}
            >
              Lưu thay đổi
            </AdminSaveButton>
          ) : (
            canEdit && (
              <Link
                className="form-btn btn btn-dark"
                to={`${base}/${encodeURIComponent(orderId)}/sua?returnUrl=${encodeURIComponent(back)}`}
              >
                Chỉnh sửa đơn hàng
              </Link>
            )
          )}
        </div>
      </div>
      <form
        onSubmit={handleSubmit}
        id="edit-order-form"
        className={readOnly ? "adm-detail-info" : undefined}
      >
        <fieldset disabled={saving}>
          <section className="edit-section">
            <h2 className="edit-section-title">Thông tin đơn hàng</h2>
            <div className="row g-3 gx-4">
              <div className="col-md-6">
                <div className="form-label">Mã đơn</div>
                <div className="adm-order-field-value">{order.order_code}</div>
              </div>
              <div className="col-md-6">
                <div className="form-label">Ngày đặt</div>
                <div className="adm-order-field-value">
                  <EmptyValue>{formatDate(order.created_at)}</EmptyValue>
                </div>
              </div>
              {fields.map(([key, label, type]) => (
                <div
                  className={
                    key === "recipient_address" ? "col-12" : "col-md-6"
                  }
                  key={key}
                >
                  <label
                    htmlFor={key}
                    className={
                      key === "recipient_address"
                        ? "edit-section-title adm-order-address-title"
                        : "form-label"
                    }
                  >
                    {label}
                    {editInformation && key !== "recipient_address" && (
                      <span className="text-danger"> *</span>
                    )}
                  </label>
                  {editInformation ? (
                    key === "recipient_address" ? (
                      <Address
                        required
                        initialAddress={order.recipient_address || ""}
                        onChange={(address) =>
                          changeField("recipient_address", address)
                        }
                      />
                    ) : (
                      <input
                        id={key}
                        className="form-control"
                        type={type}
                        placeholder={
                          key === "recipient_name"
                            ? "Nhập họ và tên người nhận"
                            : "Nhập số điện thoại người nhận"
                        }
                        required
                        value={order[key] || ""}
                        pattern={
                          key === "recipient_phone" ? "0[0-9]{9}" : undefined
                        }
                        onChange={(e) => changeField(key, e.target.value)}
                      />
                    )
                  ) : (
                    <div>
                      {key === "recipient_phone"
                        ? <EmptyValue>{formatPhone(order[key])}</EmptyValue>
                        : order[key] || <EmptyValue />}
                    </div>
                  )}
                </div>
              ))}
              <div className="col-md-6">
                <label htmlFor="status" className="form-label">
                  Trạng thái đơn hàng
                </label>
                {readOnly ? (
                  <div>
                    <span
                      className={`adm-status rounded-pill text-${state.color} bg-${state.color}-subtle`}
                      style={{ width: "8rem" }}
                    >
                      <EmptyValue>{state.label}</EmptyValue>
                    </span>
                  </div>
                ) : (
                  <AdminSelect
                    id="status"
                    value={order.status}
                    onChange={(e) => changeField("status", e.target.value)}
                    required
                  >
                    {!ORDER_STATUSES.some(
                      (item) => item.key === order.status,
                    ) && (
                      <option value={order.status} disabled>
                        {order.status}
                      </option>
                    )}
                    {ORDER_STATUSES.map((item) => (
                      <option key={item.key} value={item.key}>
                        {item.label}
                      </option>
                    ))}
                  </AdminSelect>
                )}
              </div>
              {[
                ["payment_method", "Phương thức thanh toán", PAYMENT_METHODS],
                ["payment_status", "Trạng thái thanh toán", PAYMENT_STATUSES],
              ].map(([key, label, options]) => (
                <div className="col-md-6" key={key}>
                  <label htmlFor={key} className="form-label">
                    {label}
                  </label>
                  {editInformation ? (
                    <AdminSelect
                      id={key}
                      value={order[key]}
                      onChange={(e) => changeField(key, e.target.value)}
                      required
                    >
                      {options.map((item) => (
                        <option key={item.key} value={item.key}>
                          {item.label}
                        </option>
                      ))}
                    </AdminSelect>
                  ) : (
                    <div>
                      {options.find((item) => item.key === order[key])?.label ||
                        order[key] ||
                        <EmptyValue />}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
          <section className="edit-section">
            <h2 className="edit-section-title">Sản phẩm trong đơn</h2>
            <div className="row g-3">
              <div className="col-12">
                <div className="adm-table-wrap table-responsive">
                  <table className="table adm-table adm-edit-order-table mb-0">
                    <thead>
                      <tr>
                        <th className="text-center" aria-label="Số thứ tự" />
                        <th>Sản phẩm</th>
                        <th className="text-end">Đơn giá</th>
                        <th className="text-center">Số lượng</th>
                        <th className="text-end">Thành tiền</th>
                        <th aria-hidden="true" />
                      </tr>
                    </thead>
                    <tbody>
                      {(order.order_items || []).map((item, index) => (
                        <tr key={item.order_item_id}>
                          <td className="text-center">
                            <span className="adm-stt">{index + 1}</span>
                          </td>
                          <td>
                            <div className="adm-cell">
                              <Link
                                to={`/san-pham/${item.product_id}`}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="adm-link"
                                aria-label={item.product_name}
                              >
                                <img
                                  className="adm-thumb"
                                  src={item.image_url || defaultImage}
                                  alt=""
                                  onError={(e) => {
                                    e.currentTarget.onerror = null;
                                    e.currentTarget.src = defaultImage;
                                  }}
                                />
                              </Link>
                              <div>
                                <Link
                                  to={`/san-pham/${item.product_id}`}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="adm-link"
                                >
                                  <div className="adm-name">
                                    {item.product_name}
                                  </div>
                                </Link>
                                <div className="adm-order-options">
                                  {item.color && (
                                    <span className="adm-order-option">
                                      {item.color}
                                    </span>
                                  )}
                                  {item.size && (
                                    <span className="adm-order-option">
                                      {item.size}
                                    </span>
                                  )}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="text-end text-nowrap adm-price">
                            {fmtVND(item.unit_price)}
                          </td>
                          <td className="text-center">
                            {editInformation ? (
                              <input
                                className="form-control text-center mx-auto adm-order-quantity"
                                style={{ width: 100 }}
                                aria-label={`Số lượng ${item.product_name}`}
                                type="number"
                                placeholder="Số lượng"
                                min="1"
                                max="2147483647"
                                step="1"
                                required
                                value={item.quantity}
                                onChange={(e) =>
                                  changeItem(
                                    item.order_item_id,
                                    "quantity",
                                    e.target.value,
                                  )
                                }
                              />
                            ) : (
                              item.quantity
                            )}
                          </td>
                          <td className="text-end text-nowrap adm-price">
                            {fmtVND(
                              Number(item.quantity) * Number(item.unit_price),
                            )}
                          </td>
                          <td aria-hidden="true" />
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </section>
          <section className="edit-section">
            <h2 className="edit-section-title">Tổng thanh toán</h2>
            <div className="row g-3 gx-4">
              <div className="col-md-4 d-flex flex-column">
                <div className="form-label">Tiền hàng</div>
                <div className="adm-order-field-value d-flex align-items-center flex-grow-1">
                  {fmtVND(subtotal)}
                </div>
              </div>
              {[
                ["total_discount_price", "Giảm giá"],
                ["shipping_fee", "Phí giao hàng"],
              ].map(([key, label]) => (
                <div className="col-md-4" key={key}>
                  <label htmlFor={key} className="form-label">
                    {label}
                  </label>
                  {editInformation ? (
                    <MoneyInput
                      id={key}
                      className="form-control"
                      min="0"
                      max={
                        key === "total_discount_price" ? subtotal : undefined
                      }
                      required
                      value={order[key] ?? 0}
                      onChange={(e) => changeField(key, e.target.value)}
                    />
                  ) : (
                    <div>{fmtVND(order[key])}</div>
                  )}
                </div>
              ))}
              <div className="col-12 text-end fw-bold">
                Tổng tiền:{" "}
                <span className="adm-detail-total">
                  {fmtVND(editInformation ? total : order.final_amount)}
                </span>
              </div>
            </div>
          </section>
        </fieldset>
      </form>
    </>
  );
}
