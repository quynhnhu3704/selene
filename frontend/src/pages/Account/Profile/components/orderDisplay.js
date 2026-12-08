export const formatCurrency = (amount) =>
  Number(amount || 0).toLocaleString("vi-VN") + "đ";

export const formatDate = (value) => {
  if (!value) return "—";

  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : date.toLocaleDateString("vi-VN", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
      });
};

export const getStatusMeta = (status) => {
  const normalizedStatus = String(status || "").toLowerCase();

  const statuses = {
    unpaid: {
      label: "Chưa thanh toán",
      className: "text-warning bg-warning-subtle",
    },
    pending: {
      label: "Chờ xác nhận",
      className: "text-secondary bg-secondary-subtle",
    },
    confirmed: {
      label: "Đã xác nhận",
      className: "text-primary bg-primary-subtle",
    },
    processing: { label: "Đang xử lý", className: "text-info bg-info-subtle" },
    shipping: {
      label: "Đang giao",
      className: "text-warning bg-warning-subtle",
    },
    delivered: {
      label: "Đã giao",
      className: "text-success bg-success-subtle",
    },
    completed: {
      label: "Hoàn thành",
      className: "text-success bg-success-subtle",
    },
    cancel: { label: "Đã hủy", className: "text-danger bg-danger-subtle" },
    cancelled: { label: "Đã hủy", className: "text-danger bg-danger-subtle" },
  };

  return (
    statuses[normalizedStatus] || {
      label: status || "Chưa cập nhật",
      className: "text-secondary bg-secondary-subtle",
    }
  );
};

export const paymentMethodLabel = {
  cod: "Thanh toán khi nhận hàng",
  bank: "Chuyển khoản ngân hàng",
  sepay: "SePay QR",
};
