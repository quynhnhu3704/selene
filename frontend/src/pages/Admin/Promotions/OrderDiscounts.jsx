import EmptyValue from "../components/EmptyValue";
import { ACTIVITY_STATUSES } from "./activityStatus";
import { selectVouchers } from "./voucherList";
import usePromotionListParams from "./usePromotionListParams";
import ConnectionErrorState from "../components/ConnectionErrorState";
import {
  isConnectionError,
  handleAdminError,
} from "../../../utils/connectionError";
// frontend/src/pages/Admin/Promotions/OrderDiscounts.jsx
import { useState, useMemo, useRef, useEffect } from "react";
import { Link } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { toast } from "react-toastify";
import confirmLock from "../../../utils/confirmLock";
import AdminSelect from "../components/AdminSelect";
import Pagination from "../../../components/common/Pagination";
import EmptyState from "../../../components/common/EmptyState";
import Loading from "../../../components/common/Loading";
import {
  PRODUCT_PROMOTION_FILTER_STATUSES,
  PRODUCT_SORT_OPTIONS,
  getOrderDiscountStatus,
  fmtVND,
  formatDate,
} from "./mockData";
import {
  getAdminVouchers,
  updateAdminVoucherStatus,
} from "../../../services/voucher.service";

const ITEMS_PER_PAGE = 8;
const STATUS_TABS = [{ key: "", label: "Tất cả" }, ...ACTIVITY_STATUSES];
const STATUS_LABELS = {
  active: "Hoạt động",
  inactive: "Đã khóa",
  locked: "Đã khóa",
};

const formatK = (val) => {
  if (!val || Number(val) === 0) return "0đ";
  const num = Number(val);
  if (num >= 1000 && num % 1000 === 0) {
    return `${(num / 1000).toLocaleString("vi-VN")}k`;
  }
  return fmtVND(num);
};

const getVoucherDescription = (item) => {
  if (item.description) return item.description;

  const isPercent =
    item.discount_type === "percentage" || item.discount_type === "percent";
  const isFreeShip = item.discount_type === "free_shipping";
  const minOrder = item.min_order_value ?? item.min_order ?? 0;
  const maxDiscount = item.max_discount_amount ?? 0;

  let text;
  if (isPercent) {
    text = `Giảm ${item.discount_value}%`;
    if (Number(maxDiscount) > 0) {
      text += ` tối đa ${formatK(maxDiscount)}`;
    }
  } else if (isFreeShip) {
    text = "Miễn phí vận chuyển";
    if (Number(item.discount_value) > 0) {
      text += ` tối đa ${formatK(item.discount_value)}`;
    }
  } else {
    text = `Giảm ${fmtVND(item.discount_value)}`;
  }

  if (Number(minOrder) > 0) {
    text += ` cho đơn từ ${formatK(minOrder)}`;
  }

  return text || <EmptyValue />;
};

export default function OrderDiscounts() {
  const [discounts, setDiscounts] = useState([]);
  const [updatingVoucherId, setUpdatingVoucherId] = useState("");

  const [connectionError, setConnectionError] = useState("");
  const [completedRequest, setCompletedRequest] = useState(null);
  const [refreshVersion, setRefreshVersion] = useState(0);
  const loading = completedRequest !== refreshVersion;
  const { q, status, phase, sort, page, updateFilters } =
    usePromotionListParams();

  const composing = useRef(false);

  // Restore scroll position when returning from edit page
  const saveScrollPosition = () => {
    sessionStorage.setItem("discountsScrollY", String(window.scrollY));
  };

  useEffect(() => {
    const savedY = sessionStorage.getItem("discountsScrollY");
    if (savedY) {
      window.scrollTo(0, parseInt(savedY, 10));
      sessionStorage.removeItem("discountsScrollY");
    }
  }, [loading]);

  // Fetch vouchers from API
  useEffect(() => {
    let ignore = false;
    const fetchVouchers = async () => {
      try {
        const vouchers = [];
        let nextPage = 1;
        while (true) {
          const res = await getAdminVouchers({ page: nextPage, limit: 100 });
          if (ignore) return;
          const batch = Array.isArray(res?.data) ? res.data : [];
          vouchers.push(...batch);
          if (
            !batch.length ||
            vouchers.length >= (res?.pagination?.totalItems ?? vouchers.length)
          )
            break;
          nextPage += 1;
        }
        setDiscounts(vouchers);
        setConnectionError("");
      } catch (err) {
        if (ignore) return;
        setDiscounts([]);
        if (isConnectionError(err)) {
          setConnectionError(
            handleAdminError(err, "Không thể tải danh sách voucher."),
          );
        } else {
          setConnectionError("");
          toast.error(
            handleAdminError(err, "Không thể tải danh sách voucher."),
          );
        }
      } finally {
        if (!ignore) setCompletedRequest(refreshVersion);
      }
    };

    fetchVouchers();
    return () => {
      ignore = true;
    };
  }, [refreshVersion]);

  // Apply filters and ordering to every fetched voucher before pagination.
  const filteredDiscounts = useMemo(
    () => selectVouchers(discounts, { q, status, phase, sort }),
    [discounts, q, status, phase, sort],
  );

  // Pagination calculation
  const totalItems = filteredDiscounts.length;
  const totalPages = Math.ceil(totalItems / ITEMS_PER_PAGE) || 1;
  const currentPage = Math.min(page, totalPages);
  const paginatedDiscounts = useMemo(() => {
    const start = (currentPage - 1) * ITEMS_PER_PAGE;
    return filteredDiscounts.slice(start, start + ITEMS_PER_PAGE);
  }, [filteredDiscounts, currentPage]);

  const handleReset = () => {
    updateFilters({ q: "", status: "", phase: "", sort: "default", page: 1 });
  };

  const handleToggleLock = async (item) => {
    if (updatingVoucherId) return;
    const voucherId = item.voucher_id || item.id;
    const isInactive = item.status === "inactive" || item.status === "locked";
    const nextStatus = isInactive ? "active" : "inactive";

    try {
      setUpdatingVoucherId(voucherId);
      if (
        !isInactive &&
        !(await confirmLock(
          "Khóa mã giảm giá",
          `Khóa mã giảm giá "${item.code}"?`,
        ))
      )
        return;

      await updateAdminVoucherStatus(voucherId, nextStatus);
      updateFilters({ page: currentPage });
      setRefreshVersion((version) => version + 1);
      toast.info(
        nextStatus === "inactive"
          ? `Đã dừng hoạt động mã "${item.code}"`
          : `Đã mở hoạt động lại mã "${item.code}"`,
      );
    } catch (err) {
      toast.error(
        handleAdminError(err, "Không thể đổi trạng thái voucher."),
      );
    } finally {
      setUpdatingVoucherId("");
    }
  };

  return (
    <>
      <Helmet>
        <title>Mã giảm giá | Selene</title>
      </Helmet>

      {/* ── PAGE HEADER ── */}
      <div className="adm-page-head">
        <div className="adm-page-title">Mã giảm giá</div>
        <div className="d-flex gap-2 flex-wrap">
          <Link
            to={`/admin/uu-dai/ma-giam-gia/them-moi?returnUrl=${encodeURIComponent(window.location.pathname + window.location.search)}`}
            className="form-btn btn btn-dark fw-semibold px-4"
          >
            <i className="bi bi-plus-lg me-2" />
            Thêm mã giảm giá
          </Link>
        </div>
      </div>

      {/* ── TOOLBAR ── */}
      <div className="adm-toolbar">
        <div className="adm-toolbar-search">
          <i className="bi bi-search" />
          <input
            className="form-control"
            aria-label="Tìm theo mã voucher hoặc tên ưu đãi"
            placeholder="Tìm theo mã voucher hoặc tên ưu đãi..."
            value={q}
            onCompositionStart={() => {
              composing.current = true;
            }}
            onCompositionEnd={(e) => {
              composing.current = false;
              updateFilters({ q: e.target.value, page: 1 });
            }}
            onChange={(e) => {
              updateFilters({ q: e.target.value, page: 1 });
            }}
          />
        </div>

        <AdminSelect
          icon="bi-funnel"
          aria-label="Lọc trạng thái mã giảm giá"
          value={phase}
          onChange={(e) => {
            updateFilters({ phase: e.target.value, page: 1 });
          }}
        >
          <option value="">Tất cả trạng thái</option>
          {PRODUCT_PROMOTION_FILTER_STATUSES.map((item) => (
            <option key={item.key} value={item.key}>
              {item.label}
            </option>
          ))}
        </AdminSelect>

        <AdminSelect
          icon="bi-sort-down"
          aria-label="Sắp xếp mã giảm giá"
          value={sort}
          onChange={(e) => {
            updateFilters({ sort: e.target.value, page: 1 });
          }}
        >
          {PRODUCT_SORT_OPTIONS.map((item) => (
            <option key={item.key} value={item.key}>
              {item.label}
            </option>
          ))}
        </AdminSelect>

        <button
          type="reset"
          className="form-btn btn btn-outline-dark fw-semibold mb-0 px-4"
          onClick={handleReset}
        >
          <i className="bi bi-arrow-counterclockwise me-1" /> Đặt lại
        </button>
        <div
          className="adm-tabs"
          role="group"
          aria-label="Lọc trạng thái mã giảm giá"
        >
          {STATUS_TABS.map((tab) => (
            <button
              key={tab.key}
              type="button"
              className={`adm-tab-btn${status === tab.key ? " active" : ""}`}
              aria-pressed={status === tab.key}
              onClick={() => {
                updateFilters({ status: tab.key, page: 1 });
              }}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* ── TABLE ── */}
      <div className="adm-table-wrap table-responsive overflow-x-auto">
        <table className="table adm-table mb-0" style={{ minWidth: 1050 }}>
          <thead>
            <tr>
              <th className="text-center" style={{ width: "4%" }} />
              <th style={{ width: "12%" }}>Mã giảm giá</th>
              <th style={{ width: "18%" }}>Tên ưu đãi</th>
              <th className="adm-promotion-full-color" style={{ width: "27%" }}>
                Chi tiết
              </th>
              <th
                className="text-center adm-promotion-full-color"
                style={{ width: "12%" }}
              >
                Lượt dùng
              </th>
              <th className="text-center" style={{ width: "12%" }}>
                Trạng thái
              </th>
              <th
                className="text-center adm-promotion-full-color"
                style={{ width: "15%" }}
              >
                Thời gian
              </th>
              <th className="text-center" style={{ width: "8%" }} />
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={8} className="text-center py-5">
                  <Loading text="Đang tải mã giảm giá..." />
                </td>
              </tr>
            ) : connectionError ? (
              <tr>
                <td colSpan={8} className="py-5">
                  <ConnectionErrorState
                    message={connectionError}
                    onRetry={() => setRefreshVersion((value) => value + 1)}
                  />
                </td>
              </tr>
            ) : !paginatedDiscounts.length ? (
              <tr>
                <td colSpan={8} className="page-empty py-5">
                  <EmptyState text="Không có mã giảm giá nào để hiển thị" />
                </td>
              </tr>
            ) : (
              paginatedDiscounts.map((item, index) => {
                const state = getOrderDiscountStatus(
                  item.display_status || item.status,
                );
                const stt = (currentPage - 1) * ITEMS_PER_PAGE + index + 1;
                const usedQty = item.used_quantity ?? item.used_count ?? 0;
                const totalQty = item.total_quantity ?? item.max_usage ?? <EmptyValue />;

                const voucherKey = item.voucher_id || item.id;
                const editUrl = `/admin/uu-dai/ma-giam-gia/${voucherKey}/sua?returnUrl=${encodeURIComponent(
                  window.location.pathname + window.location.search,
                )}`;

                return (
                  <tr key={voucherKey || item.code}>
                    <td className="text-center">
                      <span className="adm-stt">{stt}</span>
                    </td>
                    <td>
                      <Link
                        to={editUrl}
                        className="adm-link adm-name text-break fw-semibold adm-promotion-code"
                        title="Bấm để chỉnh sửa"
                        onClick={saveScrollPosition}
                      >
                        {item.code}
                      </Link>
                    </td>
                    <td>
                      <span className="adm-name text-break">
                        {item.name || item.code}
                      </span>
                    </td>
                    <td className="adm-promotion-full-color">
                      <div className="fw-normal text-break">
                        {getVoucherDescription(item)}
                      </div>
                    </td>
                    <td className="text-center text-nowrap adm-promotion-full-color">
                      <span className="fw-semibold">{usedQty}</span>{" "}
                      <span>/ {totalQty}</span>
                      {item.per_user_limit ? (
                        <div className="adm-sub">
                          Tối đa {item.per_user_limit} lần/khách
                        </div>
                      ) : null}
                    </td>
                    <td className="text-center">
                      <span
                        className={`adm-status rounded-pill text-${state.color} bg-${state.color}-subtle`}
                      >
                        {STATUS_LABELS[item.display_status || item.status] ||
                          (<EmptyValue>{state.label}</EmptyValue>)}
                      </span>
                    </td>
                    <td className="text-center text-nowrap adm-promotion-full-color">
                      <div className="fw-normal">
                        <EmptyValue>{formatDate(item.start_date)}</EmptyValue>
                      </div>
                      <div>đến <EmptyValue>{formatDate(item.end_date)}</EmptyValue></div>
                    </td>
                    <td className="text-center">
                      <div className="d-flex gap-2 justify-content-center">
                        <Link
                          to={editUrl}
                          className="adm-action-btn"
                          title="Chỉnh sửa"
                          aria-label={`Sửa ${item.code}`}
                          onClick={saveScrollPosition}
                        >
                          <i className="bi bi-pencil-square" />
                        </Link>
                        <button
                          type="button"
                          className={`adm-action-btn ${item.status === "inactive" || item.status === "locked" ? "unlock" : "lock"}`}
                          title={
                            item.status === "inactive" ||
                            item.status === "locked"
                              ? "Mở hoạt động lại"
                              : "Dừng hoạt động"
                          }
                          onClick={() => handleToggleLock(item)}
                          disabled={Boolean(updatingVoucherId)}
                        >
                          <i
                            className={`bi ${
                              item.status === "inactive" ||
                              item.status === "locked"
                                ? "bi-unlock"
                                : "bi-lock"
                            }`}
                          />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {/* ── PAGINATION ── */}
      {!loading && totalItems > 0 && (
        <Pagination
          page={currentPage}
          totalPages={totalPages}
          totalItems={totalItems}
          displayedCount={paginatedDiscounts.length}
          label="mã giảm giá"
          onPageChange={(nextPage) => updateFilters({ page: nextPage })}
        />
      )}
    </>
  );
}
