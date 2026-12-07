import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Loading from "../../../../components/common/Loading";
import ProductImage from "../../../../components/common/ProductImage";
import ProductLink from "../../../../components/common/ProductLink";
import { getOrderById } from "../../../../services/order.service";
import {
  formatCurrency,
  formatDate,
  getStatusMeta,
  paymentMethodLabel,
} from "./orderDisplay";

export default function OrderDetails({
  orderId,
  orderCode,
  onLoaded,
  onClose,
}) {
  const dialogRef = useRef(null);
  const onLoadedRef = useRef(onLoaded);
  const [order, setOrder] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    onLoadedRef.current = onLoaded;
  }, [onLoaded]);

  useEffect(() => {
    const dialog = dialogRef.current;
    const previousFocus = document.activeElement;
    const overflow = document.body.style.overflow;
    dialog.showModal();
    document.body.style.overflow = "hidden";
    return () => {
      dialog.close();
      document.body.style.overflow = overflow;
      previousFocus?.focus();
    };
  }, []);

  useEffect(() => {
    let current = true;
    getOrderById(orderId)
      .then((response) => {
        if (!current) return;
        if (!response.success || response.data?.order_id !== orderId) {
          throw new Error(response.message || "Không tìm thấy đơn hàng!");
        }
        setOrder(response.data);
        onLoadedRef.current(response.data);
      })
      .catch((requestError) => {
        if (current)
          setError(
            requestError.response?.data?.message ||
              "Không thể tải thông tin đơn hàng. Vui lòng thử lại.",
          );
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [orderId, revision]);

  const refresh = () => {
    setLoading(true);
    setError("");
    setRevision((value) => value + 1);
  };
  const status = getStatusMeta(order?.status);
  const onlinePayment = ["bank", "sepay"].includes(order?.payment_method);
  const canPay =
    onlinePayment &&
    order.payment_status !== "paid" &&
    !["cancel", "cancelled"].includes(order.status);

  return (
    <dialog
      ref={dialogRef}
      className="customer-order-dialog"
      aria-labelledby="customer-order-title"
      onCancel={onClose}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;
        const bounds = event.currentTarget.getBoundingClientRect();
        if (
          event.clientX < bounds.left ||
          event.clientX > bounds.right ||
          event.clientY < bounds.top ||
          event.clientY > bounds.bottom
        )
          onClose();
      }}
    >
      <div className="customer-order-content">
        <div className="customer-order-header">
          <div>
            <h5 id="customer-order-title" className="fw-bold mb-1">
              Chi tiết đơn hàng
            </h5>
            <div className="my-order-code">#{orderCode}</div>
          </div>
          <button
            type="button"
            className="customer-order-close"
            aria-label="Đóng chi tiết đơn hàng"
            onClick={onClose}
            autoFocus
          >
            <i className="bi bi-x-lg" aria-hidden="true" />
          </button>
        </div>
        <div className="customer-order-body">
          {loading ? (
            <div className="py-5">
              <Loading text="Đang tải thông tin đơn hàng..." />
            </div>
          ) : error ? (
            <div className="text-center py-4" role="alert">
              <p>{error}</p>
              <button
                type="button"
                className="btn btn-dark form-btn px-4"
                onClick={refresh}
              >
                Thử lại
              </button>
            </div>
          ) : (
            order && (
              <>
                <div className="d-flex flex-wrap align-items-center gap-3 mb-4">
                  <span
                    className={`adm-status rounded-pill ${status.className}`}
                    style={{ width: "8rem" }}
                  >
                    {status.label}
                  </span>
                  <span
                    className="small ms-auto text-end"
                    style={{ color: "#212529" }}
                  >
                    Ngày đặt: {formatDate(order.created_at)}
                  </span>
                </div>
                <div className="row g-4 mb-4">
                  <section className="col-md-6">
                    <div className="customer-order-info-card">
                      <i
                        className="bi bi-person customer-order-info-icon"
                        aria-hidden="true"
                      />
                      <h6>Thông tin nhận hàng</h6>
                      <div className="customer-order-info-name">
                        {order.recipient_name || "—"}
                      </div>
                      <i
                        className="bi bi-telephone customer-order-info-icon"
                        aria-hidden="true"
                      />
                      <div>{order.recipient_phone || "—"}</div>
                      <i
                        className="bi bi-geo-alt customer-order-info-icon"
                        aria-hidden="true"
                      />
                      <div className="text-break">
                        {order.recipient_address || "—"}
                      </div>
                    </div>
                  </section>
                  <section className="col-md-6">
                    <div className="customer-order-info-card">
                      <i
                        className="bi bi-credit-card customer-order-info-icon"
                        aria-hidden="true"
                      />
                      <h6>Thanh toán</h6>
                      <div className="customer-order-info-name">
                        {paymentMethodLabel[order.payment_method] ||
                          order.payment_method ||
                          "—"}
                      </div>
                      {onlinePayment && (
                        <>
                          <i
                            className={`bi ${order.payment_status === "paid" ? "bi-check-circle" : "bi-clock"} customer-order-info-icon`}
                            aria-hidden="true"
                          />
                          <div
                            className={
                              order.payment_status === "paid"
                                ? "text-success"
                                : "text-muted"
                            }
                          >
                            {order.payment_status === "paid"
                              ? "Đã thanh toán"
                              : "Chờ thanh toán"}
                          </div>
                        </>
                      )}
                    </div>
                  </section>
                </div>
                <div className="adm-table-wrap table-responsive customer-order-items mb-4">
                  <table className="table adm-table mb-0">
                    <thead>
                      <tr>
                        <th style={{ width: "46%" }}>Sản phẩm</th>
                        <th className="text-end">Đơn giá</th>
                        <th className="text-center">Số lượng</th>
                        <th className="text-end">Thành tiền</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(order.order_items || []).map((item, index) => (
                        <tr
                          key={
                            item.order_item_id || `${item.variant_id}-${index}`
                          }
                        >
                          <td>
                            <div className="customer-order-product">
                              <ProductLink
                                productId={item.product_id}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="customer-order-image-link"
                              >
                                <ProductImage
                                  src={item.image_url}
                                  alt={item.product_name || "Sản phẩm"}
                                  className="customer-order-image"
                                />
                              </ProductLink>
                              <div>
                                <ProductLink
                                  productId={item.product_id}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="customer-order-product-name"
                                >
                                  {item.product_name || "Sản phẩm"}
                                </ProductLink>
                                <div className="customer-order-product-options">
                                  {item.color && (
                                    <span className="customer-order-product-option">
                                      {item.color}
                                    </span>
                                  )}
                                  {item.size && (
                                    <span className="customer-order-product-option">
                                      {item.size}
                                    </span>
                                  )}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="text-end text-nowrap">
                            {formatCurrency(item.unit_price)}
                          </td>
                          <td className="text-center">{item.quantity}</td>
                          <td
                            className="text-end text-nowrap fw-medium"
                            style={{ color: "#871b1b" }}
                          >
                            {formatCurrency(
                              Number(item.unit_price) * Number(item.quantity),
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {!order.order_items?.length && (
                    <p className="p-3 mb-0 text-muted">
                      Không có thông tin sản phẩm.
                    </p>
                  )}
                </div>
                <dl className="customer-order-totals ms-auto mb-4">
                  <div>
                    <dt>Tiền hàng</dt>
                    <dd>{formatCurrency(order.total_original_price)}</dd>
                  </div>
                  <div>
                    <dt>Giảm giá</dt>
                    <dd className="text-success">
                      {formatCurrency(order.total_discount_price)}
                    </dd>
                  </div>
                  <div>
                    <dt>Phí vận chuyển</dt>
                    <dd>{formatCurrency(order.shipping_fee)}</dd>
                  </div>
                  <div className="border-top pt-2 fw-bold">
                    <dt>Tổng tiền</dt>
                    <dd>{formatCurrency(order.final_amount)}</dd>
                  </div>
                </dl>
                {order.note && (
                  <p className="text-break">
                    <strong>Ghi chú: </strong>
                    {order.note}
                  </p>
                )}
              </>
            )
          )}
        </div>
        <div className="customer-order-footer d-flex justify-content-end flex-wrap gap-2">
          <button
            type="button"
            className="form-btn btn btn-outline-dark btn-export fw-semibold px-4 d-flex align-items-center justify-content-center"
            onClick={onClose}
          >
            Đóng
          </button>
          {!loading && !error && canPay && (
            <Link
              className="form-btn btn btn-dark fw-semibold px-4"
              to={`/thanh-toan/qr?orderId=${encodeURIComponent(orderId)}`}
            >
              Thanh toán
            </Link>
          )}
        </div>
      </div>
    </dialog>
  );
}
