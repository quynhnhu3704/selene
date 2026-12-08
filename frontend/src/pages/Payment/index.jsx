import EmptyState from "../../components/common/EmptyState";
// frontend\src\pages\Payment\index.jsx
import Loading from "../../components/common/Loading";
import {
  Link,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import { useEffect, useState } from "react";
import { Helmet } from "react-helmet-async";
import Breadcrumb from "../../components/layout/Breadcrumb";
import { getOrderById } from "../../services/order.service";

import promotionStyles from "../Promotions/promotions.module.css";
import "./payment.css";
import PaymentSuccessArtwork from "./PaymentSuccessArtwork";

const fmt = (n) => Number(n || 0).toLocaleString("vi-VN") + "đ";

const getStoredPayment = (orderId) => {
  if (!orderId) return null;

  try {
    const value = sessionStorage.getItem(`selene:payment:${orderId}`);
    return value ? JSON.parse(value) : null;
  } catch {
    return null;
  }
};

export default function Payment() {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const orderIdFromUrl = searchParams.get("orderId");

  const [payment, setPayment] = useState(
    () => location.state || getStoredPayment(orderIdFromUrl),
  );
  const [paymentLoading, setPaymentLoading] = useState(() =>
    Boolean(
      orderIdFromUrl && !location.state && !getStoredPayment(orderIdFromUrl),
    ),
  );

  const [copied, setCopied] = useState(null);
  const [paid, setPaid] = useState(false);

  const isSePay = payment?.paymentMethod === "sepay";
  const bank = payment?.bank || {};
  const paymentInformation = [
    {
      label: "Ngân hàng",
      value: bank.name || bank.code,
      copyValue: bank.name || bank.code,
      key: "bank",
    },
    {
      label: "Số tài khoản",
      value: bank.account_number,
      copyValue: bank.account_number,
      key: "account",
    },
    {
      label: "Chủ tài khoản",
      value: bank.account_name,
      copyValue: bank.account_name,
      key: "accountName",
    },
    {
      label: "Mã đơn hàng",
      value: payment?.orderCode || payment?.orderId,
      copyValue: payment?.orderCode || payment?.orderId,
      key: "order",
    },
    {
      label: "Số tiền",
      value: fmt(payment?.amount),
      copyValue: payment?.amount,
      key: "amount",
      highlight: true,
    },
    {
      label: isSePay
        ? "Nội dung chuyển khoản bắt buộc"
        : "Mã tham chiếu đơn hàng",
      value: payment?.transferNote,
      copyValue: payment?.transferNote,
      key: "note",
      highlight: true,
    },
  ].filter((item) => item.value);
  const paymentSteps = isSePay
    ? [
        "Mở ứng dụng ngân hàng và chọn Quét mã QR",
        "Kiểm tra thông tin thanh toán",
        "Xác nhận chuyển khoản để hoàn tất",
      ]
    : [
        "Mở ứng dụng ngân hàng của bạn.",
        "Nhập đúng số tài khoản, tên chủ tài khoản và số tiền ở trên.",
        "Ghi mã tham chiếu đơn hàng để cửa hàng kiểm tra giao dịch nhanh hơn.",
      ];

  useEffect(() => {
    if (payment || !orderIdFromUrl) {
      return undefined;
    }

    let active = true;

    const loadPayment = async () => {
      try {
        const response = await getOrderById(orderIdFromUrl);
        const order = response.data;
        const nextPayment = {
          orderId: order.order_id,
          orderCode: order.order_code,
          amount: order.final_amount,
          paymentMethod: order.payment_method,
          transferNote: order.payment?.transfer_note || order.order_code,
          qrUrl: order.payment?.qr_url,
          bank: order.payment?.bank,
        };

        if (!active) return;

        setPayment(nextPayment);

        try {
          sessionStorage.setItem(
            `selene:payment:${order.order_id}`,
            JSON.stringify(nextPayment),
          );
        } catch {
          // Router state vẫn đủ để hiển thị phiên hiện tại nếu sessionStorage bị chặn.
        }
      } catch (error) {
        console.error("Không thể tải thông tin thanh toán:", error);
      } finally {
        if (active) setPaymentLoading(false);
      }
    };

    loadPayment();

    return () => {
      active = false;
    };
  }, [orderIdFromUrl, payment]);

  useEffect(() => {
    if (!isSePay || !payment?.orderId || paid) {
      return undefined;
    }

    let active = true;

    const checkPaymentStatus = async () => {
      try {
        const response = await getOrderById(payment.orderId);
        const order = response.data;

        if (active && order.payment_status === "paid") {
          setPaid(true);
        }
      } catch (error) {
        // Một lượt polling lỗi không nên làm gián đoạn phiên thanh toán.
        console.error("Không thể kiểm tra trạng thái thanh toán:", error);
      }
    };

    checkPaymentStatus();
    const intervalId = window.setInterval(checkPaymentStatus, 3000);

    return () => {
      active = false;
      window.clearInterval(intervalId);
    };
  }, [isSePay, paid, payment?.orderId]);

  const copyToClipboard = async (text, key) => {
    try {
      await navigator.clipboard.writeText(String(text || ""));

      setCopied(key);

      setTimeout(() => {
        setCopied(null);
      }, 2000);
    } catch (error) {
      console.error(error);
    }
  };

  if (paymentLoading) {
    return (
      <>
        <Helmet>
          <title>Đang tải thanh toán | Selene</title>
        </Helmet>

        <Breadcrumb
          items={[
            { label: "Trang chủ", path: "/" },
            { label: "Giỏ hàng", path: "/gio-hang" },
            { label: "Thanh toán" },
          ]}
        />

        <div
          className="d-flex align-items-center justify-content-center"
          style={{ minHeight: "60vh" }}
        >
          <Loading text="Đang tải thanh toán..." />
        </div>
      </>
    );
  }

  /*
   * Không có payment state
   */
  if (!payment) {
    return (
      <>
        <Helmet>
          <title>Thanh toán | Selene</title>
        </Helmet>

        <Breadcrumb
          items={[
            { label: "Trang chủ", path: "/" },
            { label: "Giỏ hàng", path: "/gio-hang" },
            { label: "Thanh toán" },
          ]}
        />

        <div
          style={{
            padding: "80px 24px",
            textAlign: "center",
            background: "#fff",
          }}
        >
          <EmptyState text="Không có thông tin thanh toán nào để hiển thị" />

          <button
            className="btn btn-dark rounded-pill px-5"
            onClick={() => navigate("/gio-hang")}
          >
            Về giỏ hàng
          </button>
        </div>
      </>
    );
  }

  /*
   * Thanh toán thành công
   */
  if (paid) {
    return (
      <>
        <Helmet>
          <title>Thanh toán thành công | Selene</title>
        </Helmet>

        <Breadcrumb
          items={[{ label: "Trang chủ", path: "/" }, { label: "Thanh toán" }]}
        />

        <section
          className="payment-success"
          aria-labelledby="payment-success-title"
        >
          <div className="payment-success-content">
            <PaymentSuccessArtwork />
            <h2 id="payment-success-title">Thanh toán thành công!</h2>
            <p className="payment-success-subtitle">
              Đơn hàng của bạn đã được xác nhận
            </p>
            <p className="payment-success-email">
              <i className="bi bi-envelope-fill" aria-hidden="true" />
              <span>
                Chúng tôi đã gửi email xác nhận đơn hàng đến hộp thư của bạn
              </span>
            </p>
            <dl className="payment-success-details">
              <div>
                <dt>Mã đơn hàng</dt>
                <dd>{payment.orderCode || payment.transferNote}</dd>
              </div>
              <div>
                <dt>Số tiền</dt>
                <dd className="payment-success-amount">
                  {fmt(payment.amount)}
                </dd>
              </div>
            </dl>
            <button
              type="button"
              className="cart-checkout-btn shop-action-btn payment-success-button"
              onClick={() => navigate("/tai-khoan/don-hang")}
            >
              <i className="bi bi-bag-check" aria-hidden="true" />
              Xem đơn hàng
            </button>
          </div>
        </section>
      </>
    );
  }

  return (
    <>
      <Helmet>
        <title>
          {`${isSePay ? "Thanh toán QR SePay" : "Chuyển khoản ngân hàng"} | Selene`}
        </title>
      </Helmet>

      <Breadcrumb
        items={[
          { label: "Trang chủ", path: "/" },
          { label: "Giỏ hàng", path: "/gio-hang" },
          { label: "Thanh toán" },
        ]}
      />

      <div className="payment-page">
        <div className="payment-heading">
          <h1 className="adm-page-title mb-0">
            {isSePay ? "Thanh toán QR SePay" : "Chuyển khoản ngân hàng"}
          </h1>
          <Link
            to="/thanh-toan"
            className="checkout-back-link d-inline-flex align-items-center gap-2 form-link-sm"
          >
            Quay lại <i className="bi bi-arrow-right" aria-hidden="true" />
          </Link>
        </div>

        <div className="row g-5 align-items-start">
          {/* QR */}
          <div className="col-12 col-lg-5">
            <div className="payment-card text-center">
              {isSePay ? (
                <>
                  <div className="mb-3">
                    <span className="payment-qr-badge">
                      <i className="bi bi-qr-code" />
                      SePay QR
                    </span>
                  </div>

                  {payment.qrUrl ? (
                    <div className="qr-wrapper mb-3">
                      {[
                        "top-left",
                        "top-right",
                        "bottom-left",
                        "bottom-right",
                      ].map((corner) => (
                        <span
                          key={corner}
                          className={`qr-corner ${corner}`}
                          aria-hidden="true"
                        />
                      ))}
                      <img
                        src={payment.qrUrl}
                        alt="Mã QR thanh toán đơn hàng"
                      />
                    </div>
                  ) : (
                    <p className="text-danger small mb-3">
                      Không thể tạo mã QR. Vui lòng dùng thông tin chuyển khoản
                      bên phải.
                    </p>
                  )}

                  <div className="payment-status" role="status">
                    <span
                      className="payment-status-spinner"
                      aria-hidden="true"
                    />
                    <div>
                      <div className="payment-status-label">
                        Trạng thái thanh toán
                      </div>
                      <strong>Đang chờ SePay xác nhận...</strong>
                    </div>
                  </div>
                </>
              ) : (
                <div className="bank-transfer-confirmation">
                  <div className="bank-transfer-artwork" aria-hidden="true">
                    <svg viewBox="0 0 144 120" fill="none">
                      <circle cx="64" cy="66" r="52" fill="#fce8eb" />
                      <g
                        stroke="#871b1b"
                        strokeWidth="3.5"
                        strokeLinejoin="round"
                      >
                        <path d="M39 53 64 39 89 53H39ZM40 54H88V60H40ZM41 84H87V90H41ZM38 90H90" />
                        <path d="M44 61V83M53 61V83M61 61V83M69 61V83M77 61V83M85 61V83" />
                      </g>
                      <path
                        d="m99 15 5-12m3 16 9-8m-4 16 12-4"
                        stroke="#871b1b"
                        strokeWidth="3.5"
                        strokeLinecap="round"
                      />
                    </svg>
                  </div>
                  <h5 className="bank-transfer-title">
                    Đơn hàng đã được ghi nhận
                  </h5>
                  <p className="bank-transfer-description">
                    Vui lòng chuyển khoản theo thông tin bên phải
                  </p>
                </div>
              )}

              <div
                style={{
                  borderTop: "1px dashed #ddd",
                  paddingTop: 18,
                }}
              >
                <div className="text-muted small">Số tiền cần thanh toán</div>

                <div className="payment-amount">{fmt(payment.amount)}</div>
              </div>
              {!isSePay && (
                <div className="bank-transfer-actions d-flex flex-wrap gap-3 mt-4">
                  <Link
                    to="/tai-khoan/don-hang"
                    className="form-btn btn btn-dark fw-semibold px-4 d-flex align-items-center justify-content-center"
                  >
                    <i className="bi bi-arrow-left me-2" aria-hidden="true" />
                    Về đơn hàng
                  </Link>
                  <Link
                    to="/san-pham"
                    className="form-btn btn btn-outline-dark btn-export fw-semibold px-4 d-flex align-items-center justify-content-center"
                  >
                    Tiếp tục mua sắm
                    <i className="bi bi-arrow-right ms-2" aria-hidden="true" />
                  </Link>
                </div>
              )}
            </div>
          </div>

          {/* INFO */}
          <div className="col-12 col-lg-7">
            <div className="payment-card">
              <h2 className="payment-section-title">Thông tin thanh toán</h2>

              {paymentInformation.map((item) => (
                <div className="payment-info" key={item.key}>
                  <div>
                    <div className="payment-info-label">{item.label}</div>

                    <div
                      className="payment-info-value"
                      style={
                        item.highlight
                          ? {
                              color: "#871B1B",
                              fontSize: 16,
                            }
                          : undefined
                      }
                    >
                      {item.value}
                    </div>
                  </div>

                  <button
                    className={promotionStyles.copy}
                    aria-label={
                      copied === item.key
                        ? `Đã sao chép ${item.label}`
                        : `Sao chép ${item.label}`
                    }
                    title={
                      copied === item.key
                        ? "Đã sao chép"
                        : `Sao chép ${item.label}`
                    }
                    type="button"
                    onClick={() => copyToClipboard(item.copyValue, item.key)}
                  >
                    <i
                      className={`bi ${copied === item.key ? "bi-check-lg" : "bi-copy"}`}
                      aria-hidden="true"
                    />
                  </button>
                </div>
              ))}

              <section className="payment-guide">
                <h2 className="payment-section-title">Hướng dẫn thanh toán</h2>
                <ol className="payment-steps">
                  {paymentSteps.map((text, index) => (
                    <li className="payment-step" key={text}>
                      <span className="payment-step-number" aria-hidden="true">
                        {index + 1}
                      </span>
                      <span>{text}</span>
                    </li>
                  ))}
                </ol>
              </section>

              <div className="payment-warning mt-4">
                <i className="bi bi-exclamation-triangle-fill me-2" />
                {isSePay
                  ? "Vui lòng chuyển khoản đúng số tiền và nội dung để SePay tự động xác nhận thanh toán."
                  : "Đơn hàng đang chờ cửa hàng kiểm tra và xác nhận giao dịch chuyển khoản."}
              </div>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
