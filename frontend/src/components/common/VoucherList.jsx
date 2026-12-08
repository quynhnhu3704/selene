import styles from "./VoucherList.module.css";

const fmt = (n) => Number(n || 0).toLocaleString("vi-VN") + "đ";
const compactMoney = (value) => {
  const amount = Number(value || 0);
  return amount >= 1000 && amount % 1000 === 0
    ? `${(amount / 1000).toLocaleString("vi-VN")}k`
    : fmt(amount);
};
const formatDate = (val) => {
  if (!val) return "";
  const d = new Date(val);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("vi-VN");
};

export default function VoucherList({
  vouchers,
  selectedCode,
  onSelect,
  disabled = false,
  copyIconOnly = false,
  buttonClassName = "",
}) {
  return (
    <div className={styles.list}>
      {vouchers.map((voucher, index) => {
        const expiry = formatDate(voucher.end_date);
        const iconOnly = copyIconOnly && selectedCode === undefined;
        const selected = selectedCode === voucher.code;
        const percentage = voucher.discount_type === "percentage";
        const shipping = voucher.discount_type === "free_shipping";
        const minimum = voucher.min_order_value ?? voucher.min_order;
        const capped = percentage && Number(voucher.max_discount_amount) > 0;
        const actionLabel = selected
          ? "Đã chọn"
          : selectedCode === undefined
            ? "Sao chép mã"
            : "Sử dụng";

        return (
          <article
            key={voucher.voucher_id || voucher.id || voucher.code}
            className={`${styles.card} ${selected ? styles.selected : ""}`}
          >
            <div
              className={`${styles.stub} ${index % 3 === 0 ? styles.deep : ""}`}
            >
              <strong className={styles.amount}>
                {shipping ? (
                  <i className="bi bi-truck" aria-label="Miễn phí vận chuyển" />
                ) : percentage ? (
                  `-${voucher.discount_value}%`
                ) : (
                  `-${compactMoney(voucher.discount_value)}`
                )}
              </strong>
              <span>
                {capped
                  ? `Tối đa ${compactMoney(voucher.max_discount_amount)}`
                  : shipping
                    ? "Miễn phí ship"
                    : `Đơn từ ${compactMoney(minimum)}`}
              </span>
            </div>
            <div className={styles.details}>
              <div className={styles.heading}>
                <h3>{voucher.name}</h3>
                <i className="bi bi-ticket-perforated" aria-hidden="true" />
              </div>
              <p className={styles.discount}>
                {percentage
                  ? `Giảm ${voucher.discount_value}%`
                  : shipping
                    ? "Ưu đãi vận chuyển"
                    : `Giảm ${fmt(voucher.discount_value)}`}
              </p>
              <p className={styles.conditions}>
                Đơn tối thiểu {fmt(minimum)}
                {capped && (
                  <> · Giảm tối đa {fmt(voucher.max_discount_amount)}</>
                )}
                {expiry && <> · HSD: {expiry}</>}
              </p>
              <div className={styles.actions}>
                <span className={styles.code}>{voucher.code}</span>
                <button
                  type="button"
                  className={`${styles.button} ${selectedCode !== undefined ? styles.selectButton : ""} ${buttonClassName}`}
                  disabled={disabled}
                  onClick={() => onSelect(voucher)}
                  aria-label={`${actionLabel} ${voucher.code}`}
                  aria-pressed={
                    selectedCode === undefined ? undefined : selected
                  }
                >
                  {selectedCode !== undefined ? (
                    <>
                      <span className={styles.buttonSizer} aria-hidden="true">
                        <i className="bi bi-check2-all" />
                        Đã chọn
                      </span>
                      <span className={styles.buttonLabel}>
                        {selected && (
                          <i className="bi bi-check2-all" aria-hidden="true" />
                        )}
                        {actionLabel}
                      </span>
                    </>
                  ) : iconOnly ? (
                    <i className="bi bi-copy" aria-hidden="true" />
                  ) : (
                    actionLabel
                  )}
                </button>
              </div>
            </div>
          </article>
        );
      })}
    </div>
  );
}
