import ProductLink from "../common/ProductLink";
import EmptyState from "../common/EmptyState";
// frontend\src\components\layout\Header.jsx
import Loading from "../common/Loading";
import { useState, useEffect, useLayoutEffect, useRef } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import logo from "../../assets/images/logo.png";
import { isLoggedIn, isAdmin, logout as clearLogin } from "../../utils/auth";
import { logout } from "../../services/auth.service";
import Swal from "sweetalert2";
import { useWishlist } from "../../context/WishlistContext";
import { useCart } from "../../context/CartContext";
import { getUser } from "../../utils/auth";
import {
  getProducts,
  getProductFilterOptions,
  saveSearchHistory,
} from "../../services/product.service";
import defaultImage from "../../assets/images/default-product.png";

const HISTORY_LIMIT = 8;
const getHistoryKey = () => {
  try {
    const accountId = isLoggedIn() && getUser()?.accountId;
    return accountId ? `selene-search-history:${accountId}` : null;
  } catch {
    return null;
  }
};
const readSearchHistory = (key) => {
  try {
    const items = JSON.parse(localStorage.getItem(key));
    return Array.isArray(items)
      ? items
          .filter((item) => typeof item === "string" && item.trim())
          .slice(0, HISTORY_LIMIT)
      : [];
  } catch {
    return [];
  }
};
const fmtPrice = (price) => Number(price || 0).toLocaleString("vi-VN") + "đ";

// Mobile/tablet luôn dùng menu thu gọn; desktop còn kiểm tra chỗ trống thực tế.
const COMPACT_HEADER_QUERY =
  "(max-width: 1024px), (max-width: 1366px) and (hover: none) and (pointer: coarse)";

export default function Header() {
  const desktopHeaderRef = useRef(null);
  const [compact, setCompact] = useState(true);
  const navigate = useNavigate();
  const location = useLocation();
  const { wishlist } = useWishlist();
  const wl = wishlist.length;
  const { cartCount } = useCart();
  const [menuOpen, setMenuOpen] = useState(false);
  const [productMenuOpen, setProductMenuOpen] = useState(false);
  const [openMenuCategories, setOpenMenuCategories] = useState({});
  const [menuCategories, setMenuCategories] = useState(null);
  const [menuCategoryError, setMenuCategoryError] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState(() =>
    location.pathname === "/san-pham"
      ? new URLSearchParams(location.search).get("q") || ""
      : "",
  );
  const [isLogin, setIsLogin] = useState(isLoggedIn());
  const [admin, setAdmin] = useState(isAdmin());
  const [historyKey, setHistoryKey] = useState(getHistoryKey);
  const [searchHistory, setSearchHistory] = useState(() =>
    readSearchHistory(getHistoryKey()),
  );
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [searchResult, setSearchResult] = useState({
    query: "",
    products: [],
    total: 0,
    error: "",
  });
  const [composing, setComposing] = useState(false);
  const desktopSearchRef = useRef(null);
  const mobileSearchRef = useRef(null);
  const keyword = searchQuery.trim();

  useEffect(() => {
    if (!menuOpen || menuCategories) return;
    let isMounted = true;
    getProductFilterOptions()
      .then((response) => {
        if (isMounted) {
          setMenuCategories(response.data.categories);
          setMenuCategoryError("");
        }
      })
      .catch(() => {
        if (isMounted)
          setMenuCategoryError("Không thể tải danh mục. Vui lòng mở lại menu.");
      });
    return () => {
      isMounted = false;
    };
  }, [menuOpen, menuCategories]);

  const updateHistory = (items) => {
    const key = getHistoryKey();
    if (!key || key !== historyKey) return;
    setSearchHistory(items);
    try {
      localStorage.setItem(key, JSON.stringify(items));
    } catch {
      // Vẫn tìm kiếm được khi trình duyệt không cho phép lưu localStorage.
    }
  };

  const saveSearch = (query) => {
    if (!query) return;
    saveSearchHistory({ keyword: query });
    updateHistory(
      [
        query,
        ...readSearchHistory(getHistoryKey()).filter(
          (item) =>
            item.toLocaleLowerCase("vi") !== query.toLocaleLowerCase("vi"),
        ),
      ].slice(0, HISTORY_LIMIT),
    );
  };

  const searchProducts = (query) => {
    if (!query) return;
    saveSearch(query);
    setSearchQuery(query);
    navigate(`/san-pham?${new URLSearchParams({ q: query }).toString()}`);
    setSuggestionsOpen(false);
    setSearchOpen(false);
  };

  useEffect(() => {
    if (!suggestionsOpen || !keyword || composing) return;
    let isCurrentRequest = true;
    const timer = setTimeout(async () => {
      try {
        const res = await getProducts({ q: keyword, limit: 4 });
        if (!isCurrentRequest) return;
        setSearchResult({
          query: keyword,
          products: res.data || [],
          total: res.pagination?.totalItems || 0,
          error: "",
        });
      } catch {
        if (isCurrentRequest)
          setSearchResult({
            query: keyword,
            products: [],
            total: 0,
            error: "Không thể tải sản phẩm. Bạn hãy thử lại nhé.",
          });
      }
    }, 250);
    return () => {
      isCurrentRequest = false;
      clearTimeout(timer);
    };
  }, [keyword, suggestionsOpen, composing]);

  useEffect(() => {
    const closeSearch = (event) => {
      if (
        !desktopSearchRef.current?.contains(event.target) &&
        !mobileSearchRef.current?.contains(event.target)
      ) {
        setSuggestionsOpen(false);
      }
    };
    document.addEventListener("pointerdown", closeSearch);
    return () => document.removeEventListener("pointerdown", closeSearch);
  }, []);

  const routeKey = JSON.stringify([location.pathname, location.search]);
  const searchContext = JSON.stringify([routeKey, compact]);
  const [previousSearchContext, setPreviousSearchContext] =
    useState(searchContext);
  if (previousSearchContext !== searchContext) {
    setPreviousSearchContext(searchContext);
    setSuggestionsOpen(false);
    setSearchOpen(false);
  }

  const navClass = ({ isActive }) =>
    isActive ? "rb-navlink rb-active" : "rb-navlink";

  const handleProductSearch = (event) => {
    event.preventDefault();

    if (!composing) searchProducts(keyword);
  };

  // Lúc nào login thành công Header sẽ tự đổi
  useEffect(() => {
    const syncLogin = () => {
      setIsLogin(isLoggedIn());
      setAdmin(isAdmin());
      const key = getHistoryKey();
      setHistoryKey(key);
      setSearchHistory(key ? readSearchHistory(key) : []);
    };
    window.addEventListener("storage", syncLogin);
    window.addEventListener("login-success", syncLogin);
    return () => {
      window.removeEventListener("storage", syncLogin);
      window.removeEventListener("login-success", syncLogin);
    };
  }, []);

  const [previousRouteKey, setPreviousRouteKey] = useState(routeKey);
  if (previousRouteKey !== routeKey) {
    setPreviousRouteKey(routeKey);
    if (location.pathname === "/san-pham") {
      setSearchQuery(new URLSearchParams(location.search).get("q") || "");
    }
  }

  // Đo cả khi đang thu gọn để có thể trở lại desktop khi đủ chỗ.
  useLayoutEffect(() => {
    const header = desktopHeaderRef.current;
    const compactHeader = window.matchMedia(COMPACT_HEADER_QUERY);
    const syncHeader = () => {
      const requiredWidth = Array.from(header.children).reduce(
        (total, group) => total + group.getBoundingClientRect().width,
        24, // Chừa tối thiểu 12px ở mỗi bên, không sửa khoảng cách trong cụm.
      );
      const nextCompact =
        compactHeader.matches ||
        requiredWidth > header.getBoundingClientRect().width;
      setCompact(nextCompact);
      if (!nextCompact) {
        setSearchOpen(false);
        setMenuOpen(false); // cũng đóng menu luôn cho sạch
      }
    };

    compactHeader.addEventListener("change", syncHeader);
    window.addEventListener("resize", syncHeader);
    const observer = new ResizeObserver(syncHeader);
    observer.observe(header);
    Array.from(header.children).forEach((group) => observer.observe(group));

    // Kiểm tra ngay khi component mount
    syncHeader();

    return () => {
      compactHeader.removeEventListener("change", syncHeader);
      window.removeEventListener("resize", syncHeader);
      observer.disconnect();
    };
  }, []);

  // Thêm đoạn này
  const handleLogout = async () => {
    const result = await Swal.fire({
      title: "Đăng xuất",
      text: "Bạn có chắc chắn muốn đăng xuất?",
      showCancelButton: true,
      confirmButtonText: "Đăng xuất",
      cancelButtonText: "Ở lại",
      reverseButtons: true,
      focusCancel: true,
      buttonsStyling: false,
      showIcon: false, // Đảm bảo không render icon mặc định

      customClass: {
        popup: "se-swal-popup",
        title: "se-swal-title",
        htmlContainer: "se-swal-text",
        confirmButton: "se-btn-confirm",
        cancelButton: "se-btn-cancel",
        actions: "se-swal-actions",
      },
    });

    // Người dùng bấm "Ở lại"
    if (!result.isConfirmed) return;

    try {
      await logout(); // gọi Backend xóa Refresh Token
    } catch (err) {
      console.log(err);
    }

    // Xóa AccessToken và User trong localStorage
    clearLogin();

    // Cập nhật Header
    window.dispatchEvent(new Event("login-success"));

    window.location.href = "/";
  };

  const renderSearch = (mobile = false) => {
    const id = mobile
      ? "mobile-search-suggestions"
      : "desktop-search-suggestions";
    const visible = suggestionsOpen && (mobile ? compact : !compact);
    const loading = keyword && (composing || searchResult.query !== keyword);
    const history = historyKey
      ? searchHistory.filter((item) =>
          item
            .toLocaleLowerCase("vi")
            .includes(keyword.toLocaleLowerCase("vi")),
        )
      : [];

    return (
      <form
        ref={mobile ? mobileSearchRef : desktopSearchRef}
        className={mobile ? "rb-search-wrap" : "rb-search rb-search-wrap ms-5"}
        onSubmit={handleProductSearch}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget))
            setSuggestionsOpen(false);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            setSuggestionsOpen(false);
            event.stopPropagation();
          }
          if (event.key === "ArrowDown" && event.target.tagName === "INPUT") {
            event.preventDefault();
            event.currentTarget
              .querySelector(
                ".rb-search-dropdown a, .rb-search-dropdown button",
              )
              ?.focus();
          }
        }}
      >
        <div className="input-group">
          <input
            className="form-control"
            value={searchQuery}
            onChange={(event) => {
              setSearchQuery(event.target.value);
              setSuggestionsOpen(true);
            }}
            onFocus={() => setSuggestionsOpen(true)}
            onCompositionStart={() => setComposing(true)}
            onCompositionEnd={() => setComposing(false)}
            placeholder="Tìm tên hoặc mã sản phẩm..."
            aria-label="Tìm tên hoặc mã sản phẩm"
            aria-expanded={visible}
            aria-controls={visible ? id : undefined}
            autoComplete="off"
            maxLength={100}
            autoFocus={mobile}
          />
          <button
            className="input-group-text"
            type="submit"
            aria-label="Tìm kiếm"
          >
            <i className="bi bi-search" />
          </button>
        </div>
        {visible && (
          <div className="rb-search-dropdown" id={id}>
            {history.length > 0 && (
              <div className="rb-search-history">
                <div className="d-flex align-items-center justify-content-between mb-2">
                  <span className="rb-search-heading">
                    <i className="bi bi-clock-history me-2" />
                    Tìm kiếm gần đây
                  </span>
                  <button
                    type="button"
                    className="rb-search-clear"
                    onClick={() => updateHistory([])}
                  >
                    Xóa tất cả
                  </button>
                </div>
                {history.map((item) => (
                  <div
                    className="d-flex align-items-center rb-search-history-row"
                    key={item}
                  >
                    <button
                      type="button"
                      className="rb-search-history-term text-start flex-grow-1 text-truncate"
                      onClick={() => searchProducts(item)}
                    >
                      <i className="bi bi-search me-2" />
                      {item}
                    </button>
                    <button
                      type="button"
                      className="rb-search-remove"
                      aria-label={`Xóa tìm kiếm ${item}`}
                      onClick={() =>
                        updateHistory(
                          searchHistory.filter((value) => value !== item),
                        )
                      }
                    >
                      <i className="bi bi-x" />
                    </button>
                  </div>
                ))}
              </div>
            )}
            {keyword ? (
              <>
                <div className="rb-search-heading rb-search-suggestions-heading px-3 pt-3 pb-2">
                  Sản phẩm gợi ý
                </div>
                <div
                  className="rb-search-results"
                  aria-live="polite"
                  aria-busy={!!loading}
                >
                  {loading ? (
                    <div className="rb-search-state rb-search-loading">
                      <Loading text="Đang tìm sản phẩm..." />
                    </div>
                  ) : searchResult.error ? (
                    <div className="rb-search-state">{searchResult.error}</div>
                  ) : searchResult.products.length === 0 ? (
                    <EmptyState
                      className="rb-search-state"
                      text="Không có sản phẩm nào để hiển thị"
                    />
                  ) : (
                    searchResult.products.map((product) => (
                      <ProductLink
                        className="rb-search-product"
                        key={product.product_id}
                        productId={product.product_id}
                        onClick={() => {
                          saveSearch(keyword);
                          setSuggestionsOpen(false);
                          setSearchOpen(false);
                        }}
                      >
                        <img
                          src={product.image_url || defaultImage}
                          alt=""
                          onError={(event) => {
                            event.currentTarget.onerror = null;
                            event.currentTarget.src = defaultImage;
                          }}
                        />
                        <div className="rb-search-product-info">
                          <span className="rb-search-category">
                            {product.category_name || "Chưa phân loại"}
                          </span>
                          <span className="rb-search-product-name">
                            {product.product_name}
                          </span>
                          <div className="rb-search-prices d-flex align-items-baseline flex-wrap mt-2">
                            <span className="rb-search-price">
                              {fmtPrice(
                                product.discount_price ??
                                  product.original_price,
                              )}
                            </span>
                            {Number(product.original_price) >
                              Number(
                                product.discount_price ??
                                  product.original_price,
                              ) && (
                              <del className="rb-search-original">
                                {fmtPrice(product.original_price)}
                              </del>
                            )}
                          </div>
                        </div>
                        <i className="bi bi-arrow-up-right rb-search-product-arrow" />
                      </ProductLink>
                    ))
                  )}
                </div>
                <button className="rb-search-all" type="submit">
                  Xem tất cả
                  {!loading && searchResult.total > 0
                    ? ` ${searchResult.total} sản phẩm`
                    : " kết quả"}
                  <i className="bi bi-arrow-right ms-2" />
                </button>
              </>
            ) : (
              history.length === 0 && (
                <div className="rb-search-state">
                  <i className="bi bi-search d-block fs-4 mb-2" />
                  Bạn đang tìm sản phẩm nào?
                  <small className="d-block mt-1">
                    Nhập tên hoặc mã để khám phá sản phẩm.
                  </small>
                </div>
              )
            )}
          </div>
        )}
      </form>
    );
  };

  return (
    <>
      {/* ══════════════════════════════════
          DESKTOP HEADER
      ══════════════════════════════════ */}
      <div
        ref={desktopHeaderRef}
        className={`rb-desktop-header${compact ? " is-compact" : ""}`}
        aria-hidden={compact}
        inert={compact}
      >
        {/* CỘT 1: LOGO */}
        <div className="rb-col-logo">
          <Link to="/">
            <img src={logo} alt="" width={150} height={75} />
          </Link>
        </div>

        {/* CỘT 2: TOPBAR + NAV */}
        <div className="rb-col-center">
          {/* HÀNG 1: HOTLINE + SEARCH */}
          <div className="rb-topbar">
            <div className="rb-topbar-left">
              <span className="me-4">
                <i
                  className="bi bi-telephone-fill me-1"
                  style={{ fontSize: "1.125em" }}
                />{" "}
                HOTLINE:
                <a href="tel:0984624532" className="rb-toplink ms-1">
                  <strong style={{ fontSize: "16px" }}>098 462 4532</strong>
                </a>
              </span>
              <span className="mx-5">
                <i
                  className="bi bi-geo-alt-fill me-1"
                  style={{ fontSize: "1.125em" }}
                />
                <Link to="/" className="rb-toplink">
                  HỆ THỐNG CỬA HÀNG
                </Link>
              </span>
            </div>

            {renderSearch()}
          </div>

          {/* HÀNG 2: NAV LINKS */}
          <div className="rb-nav">
            <NavLink to="/" end className={navClass}>
              TRANG CHỦ
            </NavLink>
            <NavLink to="/san-pham" className={navClass}>
              SẢN PHẨM<i className="bi bi-caret-down ms-2 icon-down"></i>
              <i className="bi bi-caret-up ms-2 icon-up"></i>
            </NavLink>
            <NavLink to="/bo-suu-tap" className={navClass}>
              BỘ SƯU TẬP
            </NavLink>
            <NavLink to="/tin-tuc" className={navClass}>
              TIN TỨC<i className="bi bi-caret-down ms-2 icon-down"></i>
              <i className="bi bi-caret-up ms-2 icon-up"></i>
            </NavLink>
            <NavLink to="/ve-chung-toi" className={navClass}>
              VỀ SELENE<i className="bi bi-caret-down ms-2 icon-down"></i>
              <i className="bi bi-caret-up ms-2 icon-up"></i>
            </NavLink>
            <NavLink
              to="/khuyen-mai"
              className={({ isActive }) =>
                isActive
                  ? "rb-navlink rb-promo rb-active"
                  : "rb-navlink rb-promo"
              }
            >
              <i className="bi bi-gift-fill me-1" /> KHUYẾN MÃI
            </NavLink>
          </div>
        </div>

        {/* CỘT 3: ICONS */}
        <div className="rb-topicons">
          <Link
            to="/yeu-thich"
            className="rb-icon-wrap text-decoration-none text-dark"
          >
            <div className="rb-icon-rel">
              <i className="bi bi-suit-heart fs-5" />
              <span className="rb-bdot">{wl}</span>
            </div>
            <strong className="rb-ilabel mt-1">Yêu Thích</strong>
          </Link>

          <div className="dropdown-center">
            <div
              className="rb-icon-wrap"
              role="button"
              data-bs-toggle="dropdown"
            >
              <div className="rb-icon-rel">
                <i className="bi bi-person fs-5" />
              </div>
              <strong className="rb-ilabel mt-1">Tài Khoản</strong>
            </div>

            <ul className="dropdown-menu dropdown-menu-end">
              {!isLogin ? (
                <>
                  <li>
                    <Link className="dropdown-item" to="/tai-khoan/dang-nhap">
                      <i className="bi bi-box-arrow-in-right me-1"></i> Đăng
                      nhập
                    </Link>
                  </li>
                  <li>
                    <Link className="dropdown-item" to="/tai-khoan/dang-ky">
                      <i className="bi bi-person-plus me-1"></i> Đăng ký
                    </Link>
                  </li>
                </>
              ) : (
                <>
                  <li>
                    <Link className="dropdown-item" to="/tai-khoan">
                      <i className="bi bi-person-bounding-box me-1"></i> Tài
                      khoản
                    </Link>
                  </li>
                  {admin && (
                    <>
                      <li>
                        <Link
                          className="dropdown-item"
                          to="/admin"
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          <i className="bi bi-speedometer2 me-1"></i> Trang quản
                          trị
                        </Link>
                      </li>
                    </>
                  )}
                  <li>
                    <button className="dropdown-item" onClick={handleLogout}>
                      <i className="bi bi-box-arrow-right me-1"></i> Đăng xuất
                    </button>
                  </li>
                </>
              )}
            </ul>
          </div>

          <Link
            to="/gio-hang"
            className="rb-icon-wrap text-decoration-none text-dark"
          >
            <div className="rb-icon-rel">
              <i className="bi bi-handbag fs-5" />
              <span className="rb-bdot">{cartCount}</span>
            </div>
            <strong className="rb-ilabel mt-1">Giỏ Hàng</strong>
          </Link>
        </div>
      </div>

      {/* ══════════════════════════════════
          MOBILE HEADER
      ══════════════════════════════════ */}
      <div className="rb-mobile-header">
        {/* TRÁI: hamburger + search */}
        <div className="rb-mob-left">
          <button
            className="rb-mob-btn"
            onClick={() => setMenuOpen(true)}
            aria-label="Menu"
          >
            <i className="bi bi-list" style={{ fontSize: 26 }} />
          </button>
          <button
            className="rb-mob-btn"
            onClick={() => setSearchOpen((s) => !s)}
            aria-label="Search"
          >
            <i className="bi bi-search" style={{ fontSize: 18 }} />
          </button>
        </div>

        {/* GIỮA: Logo */}
        <div className="rb-mob-logo">
          <Link to="/">
            <img src={logo} alt="" height={48} />
          </Link>
        </div>

        {/* PHẢI: icons */}
        <div className="rb-mob-right">
          <Link
            to="/yeu-thich"
            className="rb-mob-icon text-decoration-none"
            aria-label="Yêu thích"
          >
            <i className="bi bi-heart" />
            <span className="rb-mob-bdot">{wl}</span>
          </Link>

          <div className="dropdown">
            <div
              className="rb-mob-icon"
              role="button"
              data-bs-toggle="dropdown"
            >
              <i className="bi bi-person" />
            </div>

            <ul className="dropdown-menu dropdown-menu-end">
              {!isLogin ? (
                <>
                  <li>
                    <Link className="dropdown-item" to="/tai-khoan/dang-nhap">
                      <i className="bi bi-box-arrow-in-right me-1"></i> Đăng
                      nhập
                    </Link>
                  </li>
                  <li>
                    <Link className="dropdown-item" to="/tai-khoan/dang-ky">
                      <i className="bi bi-person-plus me-1"></i> Đăng ký
                    </Link>
                  </li>
                </>
              ) : (
                <>
                  <li>
                    <Link className="dropdown-item" to="/tai-khoan">
                      <i className="bi bi-person-bounding-box me-1"></i> Tài
                      khoản
                    </Link>
                  </li>
                  {admin && (
                    <>
                      <li>
                        <Link
                          className="dropdown-item"
                          to="/admin"
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          <i className="bi bi-speedometer2 me-1"></i>
                          Trang quản trị
                        </Link>
                      </li>
                    </>
                  )}
                  <li>
                    <button className="dropdown-item" onClick={handleLogout}>
                      <i className="bi bi-box-arrow-right me-1"></i> Đăng xuất
                    </button>
                  </li>
                </>
              )}
            </ul>
          </div>

          <Link to="/gio-hang" className="rb-mob-icon text-decoration-none">
            <i className="bi bi-handbag" />
            <span className="rb-mob-bdot">{cartCount}</span>
          </Link>
        </div>
      </div>

      {/* Mobile search bar dropdown */}
      {searchOpen && (
        <div className="rb-mob-search-bar">{renderSearch(true)}</div>
      )}

      {/* Overlay */}
      <div
        className={`rb-mob-overlay${menuOpen ? " open" : ""}`}
        onClick={() => setMenuOpen(false)}
      />

      {/* Drawer menu */}
      <div
        className={`rb-mob-drawer${menuOpen ? " open" : ""}`}
        inert={!menuOpen}
        aria-label="Menu mobile"
      >
        <div className="rb-mob-drawer-head">
          <img src={logo} alt="" />
          <button
            className="rb-mob-close"
            aria-label="Đóng menu"
            onClick={() => setMenuOpen(false)}
          >
            <i className="bi bi-x-lg" />
          </button>
        </div>
        <ul
          className="rb-mob-menu-list"
          onClick={(event) => {
            if (event.target.closest("a")) setMenuOpen(false);
          }}
        >
          <li>
            <NavLink to="/" end>
              <i className="bi bi-house-door" />
              <span>Trang chủ</span>
            </NavLink>
          </li>
          <li>
            <div
              className={`rb-mob-product-row${productMenuOpen || location.pathname === "/san-pham" ? " active" : ""}`}
            >
              <Link to="/san-pham">
                <i className="bi bi-handbag" />
                <span>Sản phẩm</span>
              </Link>
              <button
                type="button"
                aria-label={
                  productMenuOpen ? "Thu gọn danh mục" : "Mở danh mục"
                }
                aria-expanded={productMenuOpen}
                aria-controls="rb-mob-categories"
                onClick={() => setProductMenuOpen((open) => !open)}
              >
                <i
                  className={`bi bi-caret-${productMenuOpen ? "up" : "down"}`}
                />
              </button>
            </div>
            <ul
              className="rb-mob-submenu"
              id="rb-mob-categories"
              hidden={!productMenuOpen}
            >
              {!menuCategories && (
                <li role="status">
                  {menuCategoryError || "Đang tải danh mục..."}
                </li>
              )}
              {menuCategories?.map((category) => (
                <li key={category.category_id}>
                  {category.children?.length > 0 ? (
                    <>
                      <div className="rb-mob-product-row">
                        <Link to={`/san-pham?category=${category.category_id}`}>
                          {category.name}
                        </Link>
                        <button
                          type="button"
                          aria-label={`${openMenuCategories[category.category_id] ? "Thu gọn" : "Mở"} danh mục ${category.name}`}
                          aria-expanded={
                            !!openMenuCategories[category.category_id]
                          }
                          aria-controls={`rb-mob-category-${category.category_id}`}
                          onClick={() =>
                            setOpenMenuCategories((previous) => ({
                              ...previous,
                              [category.category_id]:
                                !previous[category.category_id],
                            }))
                          }
                        >
                          <i
                            className={`bi bi-caret-${openMenuCategories[category.category_id] ? "up" : "down"}`}
                          />
                        </button>
                      </div>
                      <ul
                        className="rb-mob-submenu"
                        id={`rb-mob-category-${category.category_id}`}
                        hidden={!openMenuCategories[category.category_id]}
                      >
                        {category.children.map((child) => (
                          <li key={child.category_id}>
                            <Link
                              to={`/san-pham?category=${child.category_id}`}
                            >
                              {child.name}
                            </Link>
                          </li>
                        ))}
                      </ul>
                    </>
                  ) : (
                    <Link to={`/san-pham?category=${category.category_id}`}>
                      {category.name}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          </li>
          <li>
            <NavLink to="/bo-suu-tap">
              <i className="bi bi-grid" />
              <span>Bộ sưu tập</span>
              <i className="bi bi-caret-right" />
            </NavLink>
          </li>
          <li>
            <NavLink to="/tin-tuc">
              <i className="bi bi-file-text" />
              <span>Tin tức</span>
            </NavLink>
          </li>
          <li>
            <NavLink to="/ve-chung-toi">
              <i className="bi bi-leaf" />
              <span>Về Selene</span>
            </NavLink>
          </li>
          <li>
            <NavLink
              to="/khuyen-mai"
              className={({ isActive }) =>
                isActive ? "promo active" : "promo"
              }
            >
              <i className="bi bi-gift" />
              <span>Khuyến mãi</span>
            </NavLink>
          </li>
        </ul>
      </div>
    </>
  );
}
