import EmptyValue from "../components/EmptyValue";
import { ACTIVITY_STATUSES } from "./activityStatus";
import usePromotionListParams from "./usePromotionListParams";
import ConnectionErrorState from "../components/ConnectionErrorState";
import {
  isConnectionError,
  handleAdminError,
} from "../../../utils/connectionError";
// frontend/src/pages/Admin/Promotions/ProductPromotions.jsx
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
  getProductPromotionStatus,
  formatDate,
} from "./mockData";
import {
  getAdminPromotions,
  updateAdminPromotionStatus,
} from "../../../services/promotion.service";

const ITEMS_PER_PAGE = 8;
const STATUS_TABS = [{ key: "", label: "Tất cả" }, ...ACTIVITY_STATUSES];
const STATUS_LABELS = {
  active: "Hoạt động",
  inactive: "Đã khóa",
  paused: "Đã khóa",
};

const getAppliedProductCount = (item) => {
  if (typeof item.applied_products_count === "number") {
    return item.applied_products_count;
  }
  if (Array.isArray(item.promotion_items)) {
    return item.promotion_items.length;
  }
  if (Array.isArray(item.product_ids)) {
    return item.product_ids.length;
  }
  const text = item.description || item.scope || "";
  const match = text.match(/\((\d+)\s*(?:SP|sản phẩm)\)/i);
  if (match) {
    return parseInt(match[1], 10);
  }
  if (
    text.toLowerCase().includes("toàn bộ") ||
    text.toLowerCase().includes("tất cả")
  ) {
    return "Tất cả";
  }
  return 0;
};

export default function ProductPromotions() {
  const [promotions, setPromotions] = useState([]);
  const [updatingPromotionId, setUpdatingPromotionId] = useState("");

  const [connectionError, setConnectionError] = useState("");
  const [completedRequest, setCompletedRequest] = useState(null);
  const [refreshVersion, setRefreshVersion] = useState(0);
  const { q, status, phase, sort, page, updateFilters } =
    usePromotionListParams();
  const [debouncedQ, setDebouncedQ] = useState(q);
  const request = useMemo(
    () => ({ page, status, phase, sort, q: debouncedQ.trim(), refreshVersion }),
    [page, status, phase, sort, debouncedQ, refreshVersion],
  );
  const loading = completedRequest !== request;
  const [pagination, setPagination] = useState({
    currentPage: 1,
    limit: ITEMS_PER_PAGE,
    totalItems: 0,
    totalPages: 1,
  });

  const composing = useRef(false);

  // Restore scroll position when returning from edit page
  const saveScrollPosition = () => {
    sessionStorage.setItem("promotionsScrollY", String(window.scrollY));
  };

  useEffect(() => {
    const savedY = sessionStorage.getItem("promotionsScrollY");
    if (savedY) {
      window.scrollTo(0, parseInt(savedY, 10));
      sessionStorage.removeItem("promotionsScrollY");
    }
  }, [loading]);

  // Debounce search query
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQ(q);
    }, 350);
    return () => clearTimeout(timer);
  }, [q]);

  // Fetch promotions from API (http://localhost:8000/api/products/manage/promotions)
  useEffect(() => {
    if (q !== debouncedQ) return;
    let ignore = false;
    const fetchPromotions = async () => {
      try {
        const res = await getAdminPromotions({
          page: request.page,
          limit: ITEMS_PER_PAGE,
          status: request.status || undefined,
          phase: request.phase || undefined,
          sort: request.sort,
          q: request.q || undefined,
        });
        if (ignore) return;

        const lastPage = Math.max(
          1,
          res?.pagination?.totalPages ?? request.page,
        );
        if (request.page > lastPage) {
          updateFilters({ page: lastPage });
          return;
        }

        const list = res?.data || [];
        setPromotions(list);
        setConnectionError("");

        if (res?.pagination) {
          setPagination({
            currentPage: res.pagination.currentPage ?? request.page,
            limit: res.pagination.limit ?? ITEMS_PER_PAGE,
            totalItems: res.pagination.totalItems ?? list.length,
            totalPages:
              res.pagination.totalPages ??
              Math.max(1, Math.ceil(list.length / ITEMS_PER_PAGE)),
          });
        } else {
          setPagination({
            currentPage: request.page,
            limit: ITEMS_PER_PAGE,
            totalItems: list.length,
            totalPages: Math.max(1, Math.ceil(list.length / ITEMS_PER_PAGE)),
          });
        }
      } catch (err) {
        if (ignore) return;
        setPromotions([]);
        setPagination({
          currentPage: request.page,
          limit: ITEMS_PER_PAGE,
          totalItems: 0,
          totalPages: 0,
        });
        if (isConnectionError(err)) {
          setConnectionError(
            handleAdminError(err, "Không thể tải danh sách khuyến mãi."),
          );
        } else {
          setConnectionError("");
          toast.error(
            handleAdminError(err, "Không thể tải danh sách khuyến mãi."),
          );
        }
      } finally {
        if (!ignore) setCompletedRequest(request);
      }
    };

    fetchPromotions();
    return () => {
      ignore = true;
    };
  }, [request, updateFilters, q, debouncedQ]);

  const handleReset = () => {
    updateFilters({ q: "", status: "", phase: "", sort: "default", page: 1 });
  };

  const handleToggleLock = async (item) => {
    if (updatingPromotionId) return;
    const promoId = item.promotion_id || item.id;
    const isPaused = item.status === "inactive" || item.status === "paused";
    const nextStatus = isPaused ? "active" : "inactive";

    try {
      setUpdatingPromotionId(promoId);
      if (
        !isPaused &&
        !(await confirmLock(
          "Khóa khuyến mãi",
          `Khóa khuyến mãi "${item.name}"?`,
        ))
      )
        return;

      await updateAdminPromotionStatus(promoId, nextStatus);
      toast.success(
        nextStatus === "inactive"
          ? `Đã dừng hoạt động khuyến mãi "${item.name}"`
          : `Đã kích hoạt khuyến mãi "${item.name}"`,
      );
      setRefreshVersion((version) => version + 1);
    } catch (err) {
      console.error(err);
      toast.error(
        handleAdminError(
          err,
          "Không thể thay đổi trạng thái khuyến mãi. Vui lòng thử lại!",
        ),
      );
    } finally {
      setUpdatingPromotionId("");
    }
  };

  const totalItems = pagination.totalItems;
  const totalPages = pagination.totalPages || 1;

  return (
    <>
      <Helmet>
        <title>Khuyến mãi | Selene</title>
      </Helmet>

      {/* ── PAGE HEADER ── */}
      <div className="adm-page-head">
        <div className="adm-page-title">Khuyến mãi</div>
        <div className="d-flex gap-2 flex-wrap">
          <Link
            to={`/admin/uu-dai/khuyen-mai/them-moi?returnUrl=${encodeURIComponent(window.location.pathname + window.location.search)}`}
            className="form-btn btn btn-dark fw-semibold px-4"
          >
            <i className="bi bi-plus-lg me-2" />
            Thêm khuyến mãi
          </Link>
        </div>
      </div>

      {/* ── TOOLBAR ── */}
      <div className="adm-toolbar">
        <div className="adm-toolbar-search">
          <i className="bi bi-search" />
          <input
            className="form-control"
            aria-label="Tìm theo mã hoặc tên chương trình"
            placeholder="Tìm theo mã hoặc tên chương trình..."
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
          aria-label="Lọc trạng thái khuyến mãi"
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
          aria-label="Sắp xếp khuyến mãi"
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
          aria-label="Lọc trạng thái khuyến mãi"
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
        <table className="table adm-table mb-0" style={{ minWidth: 1100 }}>
          <thead>
            <tr>
              <th className="text-center" style={{ width: "4%" }} />
              <th style={{ width: "22%" }}>Khuyến mãi</th>
              <th style={{ width: "25%" }}>Chương trình</th>
              <th
                className="text-center adm-promotion-full-color"
                style={{ width: "9%" }}
              >
                SP áp dụng
              </th>
              <th
                className="text-center adm-promotion-full-color"
                style={{ width: "9%" }}
              >
                Lượt dùng
              </th>
              <th className="text-center" style={{ width: "13%" }}>
                Trạng thái
              </th>
              <th
                className="text-center adm-promotion-full-color"
                style={{ width: "10%" }}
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
                  <Loading text="Đang tải khuyến mãi..." />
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
            ) : !promotions.length ? (
              <tr>
                <td colSpan={8} className="page-empty py-5">
                  <EmptyState text="Không có khuyến mãi nào để hiển thị" />
                </td>
              </tr>
            ) : (
              promotions.map((item, index) => {
                const state = getProductPromotionStatus(
                  item.display_status || item.status,
                );
                const promoCode = item.promotion_id || item.code || item.id;
                const isPaused =
                  item.status === "inactive" || item.status === "paused";
                const stt = (page - 1) * ITEMS_PER_PAGE + index + 1;
                const usedQty = item.used_quantity ?? 0;
                const totalQty =
                  Number(item.quantity_limit) > 0 ? item.quantity_limit : "∞";
                const appliedCount = getAppliedProductCount(item);
                const editUrl = `/admin/uu-dai/khuyen-mai/${encodeURIComponent(
                  promoCode,
                )}/sua?returnUrl=${encodeURIComponent(
                  window.location.pathname + window.location.search,
                )}`;

                return (
                  <tr key={promoCode || index}>
                    <td className="text-center">
                      <span className="adm-stt">{stt}</span>
                    </td>
                    <td>
                      <Link
                        to={editUrl}
                        className="adm-link adm-name text-break fw-semibold adm-promotion-code"
                        onClick={saveScrollPosition}
                        title="Bấm để chỉnh sửa"
                      >
                        {promoCode}
                      </Link>
                    </td>
                    <td>
                      <span className="adm-name text-break">
                        {item.name || promoCode}
                      </span>
                      {(item.description || item.scope) && (
                        <div className="adm-sub text-break mt-1">
                          {item.description || item.scope}
                        </div>
                      )}
                    </td>
                    <td className="text-center text-nowrap adm-promotion-full-color">
                      {appliedCount === "Tất cả" ? (
                        <span className="badge bg-secondary-subtle fw-semibold">
                          Tất cả SP
                        </span>
                      ) : (
                        <span className="fw-normal">{appliedCount}</span>
                      )}
                    </td>
                    <td className="text-center text-nowrap adm-promotion-full-color">
                      <span className="fw-semibold">{usedQty}</span>{" "}
                      <span>/ {totalQty}</span>
                      {Number(item.quantity_limit) === 0 && (
                        <div className="adm-sub">Không giới hạn</div>
                      )}
                    </td>
                    <td className="text-center text-nowrap">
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
                          aria-label={`Sửa ${item.name}`}
                          onClick={saveScrollPosition}
                        >
                          <i className="bi bi-pencil-square" />
                        </Link>
                        <button
                          type="button"
                          className={`adm-action-btn ${
                            isPaused ? "unlock" : "lock"
                          }`}
                          title={
                            isPaused
                              ? "Kích hoạt khuyến mãi"
                              : "Dừng hoạt động khuyến mãi"
                          }
                          onClick={() => handleToggleLock(item)}
                          disabled={Boolean(updatingPromotionId)}
                        >
                          <i
                            className={`bi ${
                              isPaused ? "bi-unlock" : "bi-lock"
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
          page={page}
          totalPages={totalPages}
          totalItems={totalItems}
          displayedCount={promotions.length}
          label="khuyến mãi"
          onPageChange={(nextPage) => updateFilters({ page: nextPage })}
        />
      )}
    </>
  );
}
