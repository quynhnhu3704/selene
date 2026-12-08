import EmptyState from "../../components/common/EmptyState";
// frontend\src\pages\Checkout\VoucherPicker.jsx
import Loading from "../../components/common/Loading";
import { useEffect, useState } from "react";
import VoucherList from "../../components/common/VoucherList";
import { getCustomerVouchers } from "../../services/voucher.service";
import { getVoucherDiscount } from "../../utils/voucher";

export default function VoucherPicker({
  orderValue,
  voucher,
  onChange,
  onCheckingChange,
  disabled,
}) {
  const [vouchers, setVouchers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    onChange(null);
    getCustomerVouchers()
      .then((response) => {
        if (!active) return;
        setVouchers(
          (response.data || [])
            .filter((item) => Number(item.min_order_value || 0) <= orderValue)
            .sort(
              (a, b) =>
                getVoucherDiscount(b, orderValue) -
                getVoucherDiscount(a, orderValue),
            ),
        );
      })
      .catch((requestError) => {
        if (!active) return;
        setVouchers([]);
        setError(
          requestError.response?.data?.message ||
            "Không thể tải mã khuyến mãi. Vui lòng thử lại.",
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      onCheckingChange(false);
    };
  }, [orderValue, retry, onChange, onCheckingChange]);

  return (
    <div className="checkout-card">
      <h2 className="checkout-card-title">Mã khuyến mãi</h2>
      {error && (
        <div className="small text-danger mb-3" role="alert">
          {error}
          <button
            type="button"
            className="btn btn-link btn-sm text-dark"
            disabled={disabled || loading}
            onClick={() => {
              setLoading(true);
              setError("");
              setRetry((value) => value + 1);
            }}
          >
            Tải lại
          </button>
        </div>
      )}
      {loading ? (
        <Loading text="Đang tải mã khuyến mãi..." />
      ) : (
        <>
          {!vouchers.length && (
            <EmptyState text="Không có mã khuyến mãi nào để hiển thị" />
          )}
          <div className="checkout-voucher-grid">
            <VoucherList
              vouchers={vouchers}
              selectedCode={voucher?.code || ""}
              disabled={disabled}
              onSelect={(item) => {
                onChange(voucher?.code === item.code ? null : item);
                setError("");
              }}
            />
          </div>
        </>
      )}
    </div>
  );
}
