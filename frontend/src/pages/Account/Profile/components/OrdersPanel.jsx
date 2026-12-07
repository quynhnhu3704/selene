import EmptyState from "../../../../components/common/EmptyState";
// frontend\src\pages\Account\Profile\components\OrdersPanel.jsx
import Loading from "../../../../components/common/Loading";
import Pagination from "../../../../components/common/Pagination";
import { useEffect, useRef, useState } from "react";
import Swal from "sweetalert2";
import { toast } from "react-toastify";
import { Link, useSearchParams } from "react-router-dom";
import { cancelOrder, getOrders } from "../../../../services/order.service";
import "./OrdersPanel.css";

import {
  formatCurrency,
  formatDate,
  getStatusMeta,
  paymentMethodLabel,
} from "./orderDisplay";
import OrderDetails from "./OrderDetails";
import AdminSelect from "../../../Admin/components/AdminSelect";
import { ORDER_STATUSES } from "../../../Admin/Orders/constants";

const ORDERS_PER_PAGE = 6;

export default function OrdersPanel() {
  const [searchParams, setSearchParams] = useSearchParams();
  const statusFilter = ORDER_STATUSES.some(
    (item) => item.key === searchParams.get("status"),
  ) ? searchParams.get("status") : "";
  const pageParam = Number(searchParams.get("page"));
  const requestedPage = Number.isInteger(pageParam) && pageParam > 0 ? pageParam : 1;
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [revision, setRevision] = useState(0);
  const [cancellingId, setCancellingId] = useState(null);
  const cancelLock = useRef(false);
  const [selectedOrder, setSelectedOrder] = useState(null);
  const filteredOrders = orders.filter((order) => {
    const status = String(order.status || "").toLowerCase();
    return !statusFilter ||
      (status === "cancel" ? "cancelled" : status) === statusFilter;
  });
  const totalPages = Math.ceil(filteredOrders.length / ORDERS_PER_PAGE);
  const page = Math.min(requestedPage, Math.max(1, totalPages));
  const pageOffset = (page - 1) * ORDERS_PER_PAGE;
  const displayedOrders = filteredOrders.slice(pageOffset, pageOffset + ORDERS_PER_PAGE);

  const changeStatus = (event) => {
    const value = event.target.value;
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      next.delete("page");
      if (value) next.set("status", value);
      else next.delete("status");
      return next;
    });
  };

  const changePage = (nextPage) => {
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      if (nextPage === 1) next.delete("page");
      else next.set("page", String(nextPage));
      return next;
    });
  };

  const refreshOrders = () => {
    setLoading(true);
    setError("");
    setRevision((value) => value + 1);
  };

  const updateOrderDetails = (updatedOrder) => {
    setOrders((current) =>
      current.map((order) =>
        order.order_id === updatedOrder.order_id
          ? { ...order, ...updatedOrder }
          : order,
      ),
    );
  };

  const handleCancel = async (order) => {
    if (cancelLock.current) return;
    cancelLock.current = true;
    try {
      const confirmation = await Swal.fire({
        titleText: "Hủy đơn hàng",
        text: `Hủy đơn hàng "${order.order_code || order.order_id}"?`,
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
        throw new Error(
          response.message || "Không thể hủy đơn hàng. Vui lòng thử lại.",
        );
      }
      setOrders((current) =>
        current.map((item) =>
          item.order_id === order.order_id
            ? { ...item, ...response.data, order_items: item.order_items }
            : item,
        ),
      );
      toast.success("Hủy đơn hàng thành công!");
    } catch (requestError) {
      toast.error(
        requestError.response?.data?.message ||
          (requestError.request
            ? "Không thể kết nối đến hệ thống. Vui lòng thử lại."
            : requestError.message ||
              "Không thể hủy đơn hàng. Vui lòng thử lại."),
      );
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
            throw new Error(
              "Không thể tải danh sách đơn hàng. Vui lòng thử lại.",
            );
          }
          setOrders(
            [...response.data].sort(
              (a, b) =>
                (Date.parse(b.created_at) || 0) -
                (Date.parse(a.created_at) || 0),
            ),
          );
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
        <AdminSelect
          className="customer-orders-status-filter"
          icon="bi-funnel"
          aria-label="Lọc trạng thái đơn hàng"
          value={statusFilter}
          onChange={changeStatus}
        >
          <option value="">Tất cả trạng thái</option>
          {ORDER_STATUSES.map((item) => (
            <option key={item.key} value={item.key}>
              {item.label}
            </option>
          ))}
        </AdminSelect>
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
      ) : filteredOrders.length === 0 ? (
        <div className="page-empty">
          <EmptyState text="Không có đơn hàng nào để hiển thị" />
          {orders.length === 0 && <div className="d-flex justify-content-end mt-4 customer-orders-shop-link">
            <Link to="/san-pham" className="pl-home-view-all form-link-sm">
              Mua sắm ngay <i className="bi bi-arrow-right" aria-hidden="true" />
            </Link>
          </div>}
        </div>
      ) : (
        <div className="adm-table-wrap table-responsive customer-orders-table">
          <table className="table adm-table mb-0">
            <thead>
              <tr>
                <th
                  className="text-center"
                  style={{ width: "5%" }}
                  aria-label="Số thứ tự"
                />
                <th style={{ width: "27%" }}>Mã đơn</th>
                <th className="text-center" style={{ width: "13%" }}>
                  Ngày đặt
                </th>
                <th className="text-center" style={{ width: "12%" }}>
                  SL sản phẩm
                </th>
                <th className="text-end" style={{ width: "17%" }}>
                  Tổng tiền
                </th>
                <th className="text-center" style={{ width: "21%" }}>
                  Trạng thái
                </th>
                <th className="text-center" aria-label="Thao tác" />
              </tr>
            </thead>
            <tbody>
              {displayedOrders.map((order, index) => {
                const status = getStatusMeta(order.status);
                const itemCount = (order.order_items || []).reduce(
                  (total, item) => total + Number(item.quantity || 0),
                  0,
                );

                return (
                  <tr key={order.order_id}>
                    <td className="text-center text-muted">{pageOffset + index + 1}</td>
                    <td>
                      <button
                        type="button"
                        className="adm-name fw-semibold customer-order-code-link"
                        disabled={cancellingId !== null}
                        aria-haspopup="dialog"
                        onClick={() => setSelectedOrder(order)}
                      >
                        {order.order_code || order.order_id}
                      </button>
                      <div className="adm-sub">
                        {paymentMethodLabel[order.payment_method] ||
                          order.payment_method ||
                          "—"}
                      </div>
                    </td>
                    <td className="text-center">
                      {formatDate(order.created_at)}
                    </td>
                    <td className="text-center">{itemCount}</td>
                    <td className="text-end fw-semibold">
                      {formatCurrency(order.final_amount)}
                      {Number(order.total_discount_price) > 0 && (
                        <div className="adm-sub text-success">
                          <i className="bi bi-tags me-1" aria-hidden="true" />
                          <span className="visually-hidden">Đã giảm </span>
                          {formatCurrency(order.total_discount_price)}
                        </div>
                      )}
                    </td>
                    <td className="text-center">
                      <div className="customer-order-status">
                        <span
                          className={`customer-order-status-label ${status.className
                            .split(" ")
                            .filter((name) => name.startsWith("text-"))
                            .join(" ")}`}
                        >
                          <span
                            className="customer-order-status-dot"
                            aria-hidden="true"
                          />
                          {status.label}
                        </span>
                        {["bank", "sepay"].includes(order.payment_method) && (
                          <div className="adm-sub customer-order-payment-status">
                            {order.payment_status === "paid"
                              ? "Đã thanh toán"
                              : "Chờ thanh toán"}
                          </div>
                        )}
                      </div>
                    </td>
                    <td className="text-center">
                      <div className="customer-order-actions">
                        {order.payment_method === "cod" &&
                        order.status === "pending" ? (
                          <button
                            type="button"
                            className="adm-action-btn lock"
                            title="Hủy đơn hàng"
                            aria-label={
                              cancellingId === order.order_id
                                ? "Đang hủy đơn hàng"
                                : "Hủy đơn hàng"
                            }
                            aria-busy={cancellingId === order.order_id}
                            disabled={cancellingId !== null}
                            onClick={() => handleCancel(order)}
                          >
                            {cancellingId === order.order_id ? (
                              <span
                                className="spinner-border spinner-border-sm"
                                aria-hidden="true"
                              />
                            ) : (
                              <i
                                className="bi bi-x-circle"
                                aria-hidden="true"
                              />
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
                            title="Thanh toán"
                            aria-label="Thanh toán"
                          >
                            <i className="bi bi-qr-code" aria-hidden="true" />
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
      {!loading && !error && (
        <Pagination
          page={page}
          totalPages={totalPages}
          totalItems={filteredOrders.length}
          displayedCount={displayedOrders.length}
          label="đơn hàng"
          onPageChange={changePage}
        />
      )}
      {selectedOrder && (
        <OrderDetails
          orderId={selectedOrder.order_id}
          orderCode={selectedOrder.order_code || selectedOrder.order_id}
          onLoaded={updateOrderDetails}
          onClose={() => setSelectedOrder(null)}
        />
      )}
    </>
  );
}
