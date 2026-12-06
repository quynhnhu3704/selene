// backend\product-service\src\services\wishlist.service.js
import { WishlistModel } from "../models/wishlist.model.js";

function parseImageUrls(rawImages) {
  if (Array.isArray(rawImages)) return rawImages.filter(Boolean);
  if (typeof rawImages === "string") {
    try {
      const parsed = JSON.parse(rawImages);
      return Array.isArray(parsed) ? parsed.filter(Boolean) : [];
    } catch {
      return rawImages.trim() ? [rawImages.trim()] : [];
    }
  }
  return [];
}

function formatWishlistItem(row) {
  const product = Array.isArray(row.products) ? row.products[0] : row.products;
  if (!product) return null;

  const images = parseImageUrls(product.image_urls);
  const category = Array.isArray(product.categories)
    ? product.categories[0]
    : product.categories;

  return {
    product_id: String(product.product_id),
    product_name: product.product_name,
    image_url: images[0] || "",
    second_image_url: images[1] || "",
    discount_price: product.discount_price,
    original_price: product.original_price,
    category_name: category?.name || "",
    created_at: row.created_at,
  };
}

export const getWishlist = async (accountId) => {
  const rows = await WishlistModel.getByAccountId(accountId);
  return rows.map(formatWishlistItem).filter(Boolean);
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

  const activeProduct = await WishlistModel.findActiveProductById(normalizedId);
  if (!activeProduct) {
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
    const validIds = await WishlistModel.filterActiveProductIds(uniqueIds);
    await WishlistModel.addMany(accountId, validIds);
  }

  return getWishlist(accountId);
};
