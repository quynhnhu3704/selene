// frontend/src/services/product.service.js
import http from "./http";
import { isLoggedIn } from "../utils/auth";

export const getProducts = async (
  filters = {},
  fallbackLimit = 12,
  { signal } = {},
) => {
  const normalizedFilters =
    typeof filters === "number"
      ? { page: filters, limit: fallbackLimit }
      : filters;
  const {
    q,
    categories = [],
    sizes = [],
    colors = [],
    minPrice,
    maxPrice,
    sort,
    page = 1,
    limit = 12,
  } = normalizedFilters;
  const params = { limit };

  if (q) params.q = q;
  if (categories.length > 0) params.category = categories.join(",");
  if (sizes.length > 0) params.sizes = sizes.join(",");
  if (colors.length > 0) params.colors = colors.join(",");
  if (minPrice !== undefined && minPrice !== null) {
    params.min_price = minPrice;
  }
  if (maxPrice !== undefined && maxPrice !== null) {
    params.max_price = maxPrice;
  }
  if (sort && sort !== "default") params.sort = sort;
  if (Number(page) > 1) params.page = page;

  const res = await http.get("/products/product-list", {
    signal,
    params,
    withCredentials: false,
  });

  return res.data;
};

// Lấy dữ liệu thật để dựng sidebar filter cho customer
export const getProductFilterOptions = async ({ signal } = {}) => {
  const res = await http.get("/products/product-filters", {
    signal,
    withCredentials: false,
  });

  return res.data;
};

const productCache = new Map();
const pendingProducts = new Map();
const PRODUCT_CACHE_TTL = 60_000;
const PRODUCT_CACHE_LIMIT = 40;

export const getCachedProductById = (id) => {
  const key = String(id);
  const entry = productCache.get(key);
  if (!entry) return null;
  if (entry.expiresAt <= Date.now()) {
    productCache.delete(key);
    return null;
  }
  return entry.value;
};

export const getProductById = (id) => {
  const key = String(id);
  const cached = getCachedProductById(key);
  if (cached) return Promise.resolve(cached);
  if (pendingProducts.has(key)) return pendingProducts.get(key);

  const request = http
    .get(`/products/product-detail/${encodeURIComponent(key)}`, {
      withCredentials: false,
    })
    .then((res) => {
      if (res.data?.data) {
        productCache.delete(key);
        productCache.set(key, {
          value: res.data,
          expiresAt: Date.now() + PRODUCT_CACHE_TTL,
        });
        if (productCache.size > PRODUCT_CACHE_LIMIT) {
          productCache.delete(productCache.keys().next().value);
        }
      }
      return res.data;
    })
    .finally(() => pendingProducts.delete(key));

  pendingProducts.set(key, request);
  return request;
};

export const prefetchProduct = (id) => {
  if (id == null) return;
  // A failed speculative request must not interrupt navigation; the page retries.
  void getProductById(id).catch(() => {});
};

// Lấy danh sách sản phẩm cho Admin
export const getAdminProducts = async (filters = {}) => {
  const { q, category, price, status, sort, page = 1, limit = 10 } = filters;
  const params = { limit };

  if (q) params.q = q;
  if (category) params.category = category;
  if (price) params.price = price;
  if (status) params.status = status;
  if (sort && sort !== "default") params.sort = sort;
  if (Number(page) > 1) params.page = page;

  const res = await http.get("/products/manage/products", {
    params,
  });

  return res.data;
};

// Lấy danh sách danh mục để hiển thị bộ lọc Admin
export const getAdminProductCategories = async () => {
  const res = await http.get("/products/manage/product-categories");

  return res.data;
};

// Khóa hoặc mở khóa sản phẩm
export const updateAdminProductStatus = async (productId, status) => {
  const res = await http.put(
    `/products/manage/product/change-status/${productId}`,
    {
      status,
    },
  );

  return res.data;
};

// Xuất danh sách sản phẩm ra Excel (trả về Blob)
export const exportProductsToExcel = async () => {
  const res = await http.get("/products/manage/products/export", {
    responseType: "blob",
  });

  return res.data;
};

// Lấy chi tiết sản phẩm cho Admin
export const getAdminProductDetail = async (productId) => {
  const res = await http.get(`/products/manage/product-detail/${productId}`);
  return res.data;
};

// Cập nhật sản phẩm cho Admin (Hỗ trợ gửi FormData chứa cả ảnh và biến thể)
export const updateAdminProduct = async (productId, formData) => {
  const res = await http.put(
    `/products/manage/product/update/${productId}`,
    formData,
  );

  productCache.delete(String(productId));
  return res.data;
};

// Re-export promotion APIs
export {
  getAdminPromotions,
  getAdminPromotionDetail,
  createAdminPromotion,
  updateAdminPromotion,
  updateAdminPromotionStatus,
  addProductsToPromotion,
  updatePromotionItemStatus,
} from "./promotion.service";

export const createAdminProduct = async (formData) => {
  const res = await http.post("/products/manage/product/add", formData);
  return res.data;
};

// Wishlist cá nhân hóa (đồng bộ DB auth-service khi đã đăng nhập)
export const getWishlistApi = async () => {
  const res = await http.get("/auth/wishlist");
  return res.data;
};

export const toggleWishlistApi = async (productId) => {
  const res = await http.post("/auth/wishlist/toggle", {
    product_id: String(productId),
  });
  return res.data;
};

export const mergeWishlistApi = async (productIds = []) => {
  const res = await http.post("/auth/wishlist/merge", {
    product_ids: productIds.map(String),
  });
  return res.data;
};

// Lịch sử tìm kiếm & lọc sản phẩm (đồng bộ DB khi đã đăng nhập, lưu localStorage cho guest)
const GUEST_SEARCH_HISTORY_KEY = "selene-search-history-guest";
const GUEST_SEARCH_HISTORY_LIMIT = 20;
let lastRecordedSearchSignature = "";

function normalizeSearchFilters(rawFilters = {}) {
  if (
    !rawFilters ||
    typeof rawFilters !== "object" ||
    Array.isArray(rawFilters)
  ) {
    return {};
  }
  const normalized = {};
  for (const key of ["categories", "sizes", "colors"]) {
    if (Array.isArray(rawFilters[key]) && rawFilters[key].length > 0) {
      normalized[key] = rawFilters[key]
        .map((v) => String(v).trim())
        .filter(Boolean);
    }
  }
  if (rawFilters.minPrice !== null && rawFilters.minPrice !== undefined) {
    normalized.minPrice = Number(rawFilters.minPrice);
  }
  if (rawFilters.maxPrice !== null && rawFilters.maxPrice !== undefined) {
    normalized.maxPrice = Number(rawFilters.maxPrice);
  }
  return normalized;
}

export const getGuestSearchHistory = () => {
  try {
    const items = JSON.parse(localStorage.getItem(GUEST_SEARCH_HISTORY_KEY));
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
};

export const saveSearchHistory = ({ keyword = "", filters = {} } = {}) => {
  const cleanKeyword = String(keyword || "")
    .trim()
    .slice(0, 200);
  const cleanFilters = normalizeSearchFilters(filters);

  if (!cleanKeyword && Object.keys(cleanFilters).length === 0) {
    return;
  }

  const signature = JSON.stringify({
    keyword: cleanKeyword.toLowerCase(),
    filters: cleanFilters,
  });
  if (signature === lastRecordedSearchSignature) {
    return;
  }
  lastRecordedSearchSignature = signature;

  if (isLoggedIn()) {
    http
      .post("/auth/search-history", {
        keyword: cleanKeyword,
        filters: cleanFilters,
      })
      .catch(() => {
        // Không làm gián đoạn trải nghiệm tìm kiếm nếu ghi log thất bại.
      });
    return;
  }

  try {
    const existing = getGuestSearchHistory().filter(
      (item) =>
        JSON.stringify({
          keyword: String(item?.keyword || "")
            .trim()
            .toLowerCase(),
          filters: item?.filters || {},
        }) !== signature,
    );
    const next = [
      {
        keyword: cleanKeyword,
        filters: cleanFilters,
        created_at: new Date().toISOString(),
      },
      ...existing,
    ].slice(0, GUEST_SEARCH_HISTORY_LIMIT);
    localStorage.setItem(GUEST_SEARCH_HISTORY_KEY, JSON.stringify(next));
  } catch {
    // Bỏ qua nếu trình duyệt chặn localStorage.
  }
};
