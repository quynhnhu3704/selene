// backend\auth-service\src\services\wishlist.service.js
import { WishlistModel } from "../models/wishlist.model.js";

const PRODUCT_SERVICE_URL = (
  process.env.PRODUCT_SERVICE_URL || "http://127.0.0.1:8002"
).replace(/\/$/, "");

async function fetchProductDetail(productId) {
  try {
    const res = await fetch(
      `${PRODUCT_SERVICE_URL}/product-detail/${encodeURIComponent(productId)}`,
      { signal: AbortSignal.timeout(5000) },
    );
    if (!res.ok) return null;
    const json = await res.json();
    return json?.data || null;
  } catch {
    return null;
  }
}

function formatWishlistProduct(product, createdAt) {
  if (!product) return null;
  const images = Array.isArray(product.images)
    ? product.images
    : Array.isArray(product.image_urls)
      ? product.image_urls
      : [];

  return {
    product_id: String(product.product_id),
    product_name: product.product_name || "",
    image_url: product.image_url || images[0] || "",
    second_image_url: product.second_image_url || images[1] || "",
    discount_price: product.discount_price,
    original_price: product.original_price,
    category_name: product.category_name || "",
    created_at: createdAt,
  };
}

export const getWishlist = async (accountId) => {
  const rows = await WishlistModel.getByAccountId(accountId);
  if (!rows.length) return [];

  const enriched = await Promise.all(
    rows.map(async (row) => {
      const product = await fetchProductDetail(row.product_id);
      return formatWishlistProduct(product, row.created_at);
    }),
  );

  return enriched.filter(Boolean);
};

export const toggleWishlist = async (accountId, productId) => {
  const normalizedId = String(productId || "").trim();
  if (!normalizedId) {
    throw new Error("Thiếu mã sản phẩm (product_id)!");
  }

  const alreadyExists = await WishlistModel.exists(accountId, normalizedId);
  if (alreadyExists) {
    await WishlistModel.remove(accountId, normalizedId);
    return {
      product_id: normalizedId,
      in_wishlist: false,
      action: "removed",
    };
  }

  const product = await fetchProductDetail(normalizedId);
  if (!product) {
    throw new Error("Sản phẩm không tồn tại hoặc đã ngừng kinh doanh!");
  }

  await WishlistModel.add(accountId, normalizedId);
  return {
    product_id: normalizedId,
    in_wishlist: true,
    action: "added",
  };
};

export const mergeWishlist = async (accountId, productIds = []) => {
  const uniqueIds = [
    ...new Set(
      (Array.isArray(productIds) ? productIds : [])
        .map((id) => String(id || "").trim())
        .filter(Boolean),
    ),
  ];

  if (uniqueIds.length > 0) {
    const checks = await Promise.all(
      uniqueIds.map(async (pid) =>
        (await fetchProductDetail(pid)) ? pid : null,
      ),
    );
    const validIds = checks.filter(Boolean);
    await WishlistModel.addMany(accountId, validIds);
  }

  return getWishlist(accountId);
};
