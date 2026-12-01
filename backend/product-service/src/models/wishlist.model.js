// backend\product-service\src\models\wishlist.model.js
import { supabase } from "../configs/supabase.js";

export const WishlistModel = {
  // Lấy danh sách sản phẩm yêu thích của tài khoản kèm thông tin sản phẩm đang hoạt động
  getByAccountId: async (accountId) => {
    const { data: wishlistRows, error: wishlistError } = await supabase
      .from("user_wishlists")
      .select("wishlist_id, product_id, created_at")
      .eq("account_id", String(accountId))
      .order("created_at", { ascending: false });

    if (wishlistError) throw wishlistError;
    if (!wishlistRows?.length) return [];

    const productIds = [
      ...new Set(wishlistRows.map((row) => String(row.product_id)).filter(Boolean)),
    ];

    const { data: products, error: productError } = await supabase
      .from("products")
      .select(
        `
        product_id,
        product_name,
        image_urls,
        original_price,
        discount_price,
        status,
        categories!inner (
          name,
          status
        )
      `,
      )
      .in("product_id", productIds)
      .eq("status", "active")
      .eq("categories.status", "active");

    if (productError) throw productError;

    const productMap = new Map(
      (products || []).map((product) => [String(product.product_id), product]),
    );

    return wishlistRows
      .map((row) => {
        const product = productMap.get(String(row.product_id));
        if (!product) return null;
        return {
          ...row,
          products: product,
        };
      })
      .filter(Boolean);
  },

  // Kiểm tra sản phẩm đã có trong danh sách yêu thích chưa
  exists: async (accountId, productId) => {
    const { data, error } = await supabase
      .from("user_wishlists")
      .select("wishlist_id")
      .eq("account_id", String(accountId))
      .eq("product_id", String(productId))
      .maybeSingle();

    if (error) throw error;
    return Boolean(data);
  },

  // Kiểm tra sản phẩm tồn tại và đang mở bán
  findActiveProductById: async (productId) => {
    const { data, error } = await supabase
      .from("products")
      .select("product_id, status, categories!inner(status)")
      .eq("product_id", String(productId))
      .eq("status", "active")
      .eq("categories.status", "active")
      .maybeSingle();

    if (error) throw error;
    return data;
  },

  // Lọc danh sách product_id hợp lệ đang mở bán
  filterActiveProductIds: async (productIds) => {
    if (!productIds.length) return [];
    const { data, error } = await supabase
      .from("products")
      .select("product_id, categories!inner(status)")
      .in("product_id", productIds.map(String))
      .eq("status", "active")
      .eq("categories.status", "active");

    if (error) throw error;
    return (data || []).map((row) => String(row.product_id));
  },

  // Thêm sản phẩm vào wishlist (bỏ qua nếu đã tồn tại)
  add: async (accountId, productId) => {
    const { error } = await supabase
      .from("user_wishlists")
      .upsert(
        { account_id: String(accountId), product_id: String(productId) },
        { onConflict: "account_id,product_id", ignoreDuplicates: true },
      );

    if (error) throw error;
  },

  // Đồng bộ nhiều sản phẩm từ localStorage lên DB
  addMany: async (accountId, productIds) => {
    if (!productIds.length) return;
    const rows = productIds.map((productId) => ({
      account_id: String(accountId),
      product_id: String(productId),
    }));

    const { error } = await supabase
      .from("user_wishlists")
      .upsert(rows, {
        onConflict: "account_id,product_id",
        ignoreDuplicates: true,
      });

    if (error) throw error;
  },

  // Xóa sản phẩm khỏi wishlist
  remove: async (accountId, productId) => {
    const { error } = await supabase
      .from("user_wishlists")
      .delete()
      .eq("account_id", String(accountId))
      .eq("product_id", String(productId));

    if (error) throw error;
  },
};
