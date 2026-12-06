import EmptyState from "../../../../components/common/EmptyState";
// frontend\src\pages\Account\Profile\components\OrdersPanel.jsx
import Loading from "../../../../components/common/Loading";
import { useEffect, useRef, useState } from "react";
import Swal from "sweetalert2";
import { toast } from "react-toastify";
import { Link } from "react-router-dom";
import { cancelOrder, getOrders } from "../../../../services/order.service";
import "./OrdersPanel.css";

import { formatCurrency, formatDate, getStatusMeta, paymentMethodLabel } from "./orderDisplay";
import OrderDetails from "./OrderDetails";

export default function OrdersPanel() {
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [revision, setRevision] = useState(0);
  const [cancellingId, setCancellingId] = useState(null);
  const cancelLock = useRef(false);
  const [selectedOrder, setSelectedOrder] = useState(null);

  const refreshOrders = () => {
    setLoading(true);
    setError("");
    setRevision((value) => value + 1);
  };

  const updateOrderDetails = (updatedOrder) => {
    setOrders((current) => current.map((order) =>
      order.order_id === updatedOrder.order_id ? { ...order, ...updatedOrder } : order,
    ));
  };

  const handleCancel = async (order) => {
    if (cancelLock.current) return;
    cancelLock.current = true;
    try {
      const confirmation = await Swal.fire({
        titleText: `Hủy đơn hàng ${order.order_code || order.order_id}?`,
        text: "Đơn hàng sẽ được chuyển sang trạng thái Đã hủy.",
        showCancelButton: true,
        cancelButtonText: "Quay lại",
        confirmButtonText: "Xác nhận",
        reverseButtons: true,
        focusCancel: true,
        buttonsStyling: false,
        customClass: {
          popup: "se-swal-popup",
          title: "se-swal-title",
          htmlContainer: "se-swal-text",
          confirmButton: "se-btn-confirm",
          cancelButton: "se-btn-cancel",
          actions: "se-swal-actions",
        },
      });
      if (!confirmation.isConfirmed) return;
      setCancellingId(order.order_id);
      const response = await cancelOrder(order.order_id);
      if (!response.success || response.data?.status !== "cancelled") {
        throw new Error(response.message || "Không thể hủy đơn hàng. Vui lòng thử lại.");
      }
      setOrders((current) => current.map((item) =>
        item.order_id === order.order_id
          ? { ...item, ...response.data, order_items: item.order_items }
          : item,
      ));
      toast.success("Hủy đơn hàng thành công!");
    } catch (requestError) {
      toast.error(requestError.response?.data?.message ||
        (requestError.request
          ? "Không thể kết nối đến hệ thống. Vui lòng thử lại."
          : requestError.message || "Không thể hủy đơn hàng. Vui lòng thử lại."));
      // Reconcile stale status or a response lost after the server committed.
      refreshOrders();
    } finally {
      cancelLock.current = false;
      setCancellingId(null);
    }
  };

  useEffect(() => {
    let isCurrentRequest = true;
    getOrders()
      .then((response) => {
        if (isCurrentRequest) {
          setError("");
          if (!response.success || !Array.isArray(response.data)) {
            throw new Error("Không thể tải danh sách đơn hàng. Vui lòng thử lại.");
          }
          setOrders([...response.data].sort((a, b) =>
            (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0),
          ));
        }
      })
      .catch((requestError) => {
        if (!isCurrentRequest) return;
        console.error("Không thể tải danh sách đơn hàng:", requestError);
        setError(
          requestError.response?.data?.message ||
            "Không thể tải danh sách đơn hàng. Vui lòng thử lại.",
        );
      })
      .finally(() => {
        if (isCurrentRequest) setLoading(false);
      });
    return () => {
      isCurrentRequest = false;
    };
  }, [revision]);

  return (
    <>

      <div className="d-flex flex-wrap align-items-center justify-content-between gap-3 mb-3">
        <h5 className="page-panel-title mb-0">ĐƠN HÀNG CỦA BẠN</h5>
        <button type="button" className="btn btn-outline-dark form-btn btn-sm px-3"
          disabled={loading || cancellingId !== null} onClick={refreshOrders}>
          <i className="bi bi-arrow-clockwise me-2" aria-hidden="true" />
          Tải lại
        </button>
      </div>

      {loading ? (
        <div className="page-empty">
          <Loading text="Đang tải đơn hàng..." />
        </div>
      ) : error ? (
        <div className="page-empty">
          <i className="bi bi-exclamation-circle page-empty-icon" />
          <p className="mt-3 mb-3 text-muted" style={{ fontSize: 14 }}>
            {error}
          </p>
          <button
            className="btn btn-dark px-4 form-btn fw-semibold"
            type="button"
            onClick={refreshOrders}
          >
            Thử lại
          </button>
        </div>
      ) : orders.length === 0 ? (
        <div className="page-empty">
          <EmptyState text="Không có đơn hàng nào để hiển thị" />
          <Link
            to="/san-pham"
            className="btn btn-dark mt-3 px-4 form-btn fw-semibold"
          >
            Mua sắm ngay
          </Link>
        </div>
      ) : (
        <div className="adm-table-wrap table-responsive customer-orders-table">
          <table className="table adm-table mb-0">
            <thead>
              <tr>
                <th style={{ width: "27%" }}>Mã đơn</th>
                <th style={{ width: "13%" }}>Ngày đặt</th>
                <th style={{ width: "12%" }}>Sản phẩm</th>
                <th className="text-end" style={{ width: "17%" }}>Tổng tiền</th>
                <th className="text-center" style={{ width: "21%" }}>Trạng thái</th>
                <th className="text-end">Thao tác</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((order) => {
                const status = getStatusMeta(order.status);
                const itemCount = (order.order_items || []).reduce(
                  (total, item) => total + Number(item.quantity || 0),
                  0,
                );

                return (
                  <tr key={order.order_id}>
                    <td>
                      <button type="button" className="adm-name fw-semibold customer-order-code-link"
                        disabled={cancellingId !== null}
                        aria-haspopup="dialog"
                        onClick={() => setSelectedOrder(order)}>
                        #{order.order_code || order.order_id}
                      </button>
                      <div className="adm-sub">
                        {paymentMethodLabel[order.payment_method] ||
                          order.payment_method ||
                          "—"}
                      </div>
                    </td>
                    <td>
                      {formatDate(order.created_at)}
                    </td>
                    <td>
                      {itemCount ? `${itemCount} sản phẩm` : "—"}
                    </td>
                    <td className="text-end fw-semibold">
                      {formatCurrency(order.final_amount)}
                      {Number(order.total_discount_price) > 0 && (
                        <div className="adm-sub text-success">
                          Đã giảm {formatCurrency(order.total_discount_price)}
                        </div>
                      )}
                    </td>
                    <td className="text-center">
                      <span className={`adm-status rounded-pill ${status.className}`} style={{ width: "8rem" }}>
                        {status.label}
                      </span>
                      {["bank", "sepay"].includes(order.payment_method) && (
                        <div className="adm-sub">
                          {order.payment_status === "paid"
                            ? "Đã thanh toán"
                            : "Chờ thanh toán"}
                        </div>
                      )}
                    </td>
                    <td className="text-end">
                      <div className="customer-order-actions">
                      {order.payment_method === "cod" && order.status === "pending" ? (
                        <button
                          type="button"
                          className="adm-action-btn lock"
                          title="Hủy đơn hàng"
                          aria-label={cancellingId === order.order_id ? "Đang hủy đơn hàng" : "Hủy đơn hàng"}
                          aria-busy={cancellingId === order.order_id}
                          disabled={cancellingId !== null}
                          onClick={() => handleCancel(order)}
                        >
                          {cancellingId === order.order_id ? (
                            <span className="spinner-border spinner-border-sm" aria-hidden="true" />
                          ) : (
                            <i className="bi bi-x-circle" aria-hidden="true" />
                          )}
                        </button>
                      ) : ["bank", "sepay"].includes(order.payment_method) &&
                      !["cancel", "cancelled"].includes(order.status) &&
                      order.payment_status !== "paid" ? (
                        <Link
                          to={`/thanh-toan/qr?orderId=${encodeURIComponent(
                            order.order_id,
                          )}`}
                          className="adm-action-btn unlock"
                          title="Thanh toán" aria-label="Thanh toán"
                        >
                          <i className="bi bi-credit-card" aria-hidden="true" />
                        </Link>
                      ) : null}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {selectedOrder && (
        <OrderDetails orderId={selectedOrder.order_id}
          orderCode={selectedOrder.order_code || selectedOrder.order_id}
          onLoaded={updateOrderDetails} onClose={() => setSelectedOrder(null)} />
      )}
    </>
  );
}
