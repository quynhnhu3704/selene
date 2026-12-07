import { selectPromotions } from "../utils/promotionList.js";
// backend\product-service\src\models\promotion.model.js
import { supabase } from "../configs/supabase.js";

// Helper trích xuất chính xác duy nhất 1 ảnh đầu tiên dạng URL hợp lệ
const extractFirstImageUrl = (raw) => {
  if (!raw) return null;
  if (Array.isArray(raw)) {
    for (const item of raw) {
      const found = extractFirstImageUrl(item);
      if (found) return found;
    }
    return null;
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (
      !trimmed ||
      trimmed === "[" ||
      trimmed === "]" ||
      trimmed === "null" ||
      trimmed === "undefined"
    ) {
      return null;
    }
    if (trimmed.startsWith("[") || trimmed.startsWith("{")) {
      try {
        const parsed = JSON.parse(trimmed);
        return extractFirstImageUrl(parsed);
      } catch {
        return null;
      }
    }
    const clean = trimmed.replace(/^["']|["']$/g, "").trim();
    return clean.length >= 5 ? clean : null;
  }
  return null;
};

export const PromotionModel = {
  getAllActiveProductIds: async () => {
    const ids = [];
    for (let from = 0; ; from += 500) {
      const { data, error } = await supabase
        .from("products")
        .select("product_id")
        .eq("status", "active")
        .order("product_id")
        .range(from, from + 499);
      if (error) throw error;
      ids.push(...(data || []).map((item) => item.product_id));
      if (!data || data.length < 500) return ids;
    }
  },
  // Kiểm tra tên chương trình khuyến mãi đã tồn tại chưa
  checkNameExists: async (name) => {
    const { data, error } = await supabase
      .from("promotions")
      .select("promotion_id")
      .ilike("name", name)
      .maybeSingle();

    if (error) throw error;
    return data;
  },

  // Kiểm tra xem tất cả các product_id trong mảng truyền vào có tồn tại trong bảng products không
  checkProductsExist: async (productIds) => {
    if (!productIds || productIds.length === 0) return [];

    const { data, error } = await supabase
      .from("products")
      .select(
        "product_id, product_name, price, original_price, discount_price, image_urls, status",
      )
      .in("product_id", productIds);

    if (error) throw error;
    return data || [];
  },

  // Tạo mới 1 khuyến mãi vào bảng promotions
  create: async (promotionData) => {
    const { data, error } = await supabase
      .from("promotions")
      .insert([
        {
          promotion_id: promotionData.promotion_id,
          name: promotionData.name,
          description: promotionData.description || null,
          discount_type: promotionData.discount_type,
          discount_value: promotionData.discount_value,
          quantity_limit: promotionData.quantity_limit ?? 0,
          used_quantity: promotionData.used_quantity ?? 0,
          start_date: promotionData.start_date,
          end_date: promotionData.end_date,
          status: promotionData.status || "active",
          created_at: promotionData.created_at,
          updated_at: promotionData.updated_at,
        },
      ])
      .select();

    if (error) throw error;
    return data[0];
  },

  // Thêm danh sách sản phẩm áp dụng vào bảng promotion_items
  createPromotionItems: async (itemsData) => {
    if (!itemsData || itemsData.length === 0) return [];

    const currentTime = new Date().toISOString();
    const formattedItems = itemsData.map((item) => ({
      promotion_item_id: item.promotion_item_id,
      promotion_id: item.promotion_id,
      product_id: item.product_id,
      created_at: item.created_at || currentTime,
      updated_at: item.updated_at || currentTime,
      status: item.status || "active",
    }));

    const { data, error } = await supabase
      .from("promotion_items")
      .insert(formattedItems)
      .select();

    if (error) throw error;
    return data;
  },

  // Lấy danh sách khuyến mãi có phân trang (chỉ lấy danh sách các chương trình khuyến mãi)
  getPromotionsWithPagination: async (from, to, filters = {}) => {
    // Filter and sort the complete result before pagination. Batch around API row caps.
    const rows = [];
    const batchSize = 500;
    for (let offset = 0; ; offset += batchSize) {
      let query = supabase
        .from("promotions")
        .select("*")
        .order("promotion_id")
        .range(offset, offset + batchSize - 1);
      if (filters.q) {
        query = query.or(
          `name.ilike.%${filters.q}%,promotion_id.ilike.%${filters.q}%`,
        );
      }
      const { data, error } = await query;
      if (error) throw error;
      rows.push(...(data || []));
      if (!data || data.length < batchSize) break;
    }
    const selected = selectPromotions(rows, filters);
    return {
      data:
        from !== undefined && to !== undefined
          ? selected.slice(from, to + 1)
          : selected,
      count: selected.length,
    };
  },

  getAppliedProductsCountMap: async (promotionIds = []) => {
    if (!promotionIds || promotionIds.length === 0) return {};
    const { data, error } = await supabase
      .from("promotion_items")
      .select("promotion_id, product_id")
      .in("promotion_id", promotionIds);

    if (error) {
      console.warn("Lỗi khi đếm promotion_items:", error.message);
      return {};
    }

    const map = {};
    (data || []).forEach((item) => {
      if (!map[item.promotion_id]) {
        map[item.promotion_id] = new Set();
      }
      if (item.product_id) {
        map[item.promotion_id].add(item.product_id);
      }
    });

    const countMap = {};
    Object.keys(map).forEach((pId) => {
      countMap[pId] = map[pId].size;
    });
    return countMap;
  },

  // Cập nhật trạng thái khuyến mãi theo ID
  updateStatus: async (promotion_id, status, updated_at) => {
    const { data, error } = await supabase
      .from("promotions")
      .update({
        status,
        updated_at,
      })
      .eq("promotion_id", promotion_id)
      .select();

    if (error) throw error;
    return data[0];
  },

  // Kiểm tra tên muốn sửa có bị trùng với khuyến mãi KHÁC không
  checkNameExistsForUpdate: async (name, currentPromotionId) => {
    const { data, error } = await supabase
      .from("promotions")
      .select("promotion_id")
      .ilike("name", name)
      .neq("promotion_id", currentPromotionId)
      .maybeSingle();

    if (error) throw error;
    return data;
  },

  // Lấy 1 bản ghi khuyến mãi theo ID (kèm danh sách promotion_items + products)
  getPromotionById: async (promotion_id) => {
    const { data: promo, error } = await supabase
      .from("promotions")
      .select("*")
      .eq("promotion_id", promotion_id)
      .maybeSingle();

    if (error) throw error;
    if (!promo) return null;

    const { data: items, error: itemsError } = await supabase
      .from("promotion_items")
      .select("*")
      .eq("promotion_id", promotion_id);

    if (itemsError) throw itemsError;

    const productIds = [
      ...new Set((items || []).map((item) => item.product_id).filter(Boolean)),
    ];

    let productsMap = {};
    if (productIds.length > 0) {
      const { data: productsData, error: productsError } = await supabase
        .from("products")
        .select(
          "product_id, product_name, image_urls, price, original_price, discount_price, status",
        )
        .in("product_id", productIds);

      if (productsError) throw productsError;

      (productsData || []).forEach((prod) => {
        const firstImg = extractFirstImageUrl(
          prod.image_urls || prod.image_url,
        );

        productsMap[prod.product_id] = {
          ...prod,
          image_url: firstImg,
          image_urls: firstImg ? [firstImg] : [],
        };
      });
    }

    const promoItems = (items || []).map((item) => ({
      ...item,
      products: productsMap[item.product_id] || null,
    }));

    return {
      ...promo,
      promotion_items: promoItems,
    };
  },

  // Cập nhật thông tin bản ghi promotions
  update: async (promotion_id, updateData) => {
    const { data, error } = await supabase
      .from("promotions")
      .update(updateData)
      .eq("promotion_id", promotion_id)
      .select();

    if (error) throw error;
    return data[0];
  },

  // Xóa các sản phẩm áp dụng cũ trong promotion_items của 1 khuyến mãi
  deletePromotionItems: async (promotion_id) => {
    const { error } = await supabase
      .from("promotion_items")
      .delete()
      .eq("promotion_id", promotion_id);

    if (error) throw error;
  },

  // Cập nhật trạng thái cho tất cả các promotion_items thuộc 1 khuyến mãi
  updatePromotionItemsStatus: async (promotion_id, status, updated_at) => {
    const { error } = await supabase
      .from("promotion_items")
      .update({
        status,
        updated_at: updated_at || new Date().toISOString(),
      })
      .eq("promotion_id", promotion_id);

    if (error) throw error;
  },

  // Tính toán lại và cập nhật discount_price trong bảng products cho các sản phẩm
  recalculateProductsDiscountPrice: async (productIds) => {
    if (!productIds || productIds.length === 0) return;

    const uniqueProductIds = [
      ...new Set(productIds.map((id) => String(id).trim()).filter(Boolean)),
    ];
    if (uniqueProductIds.length === 0) return;

    // 1. Lấy thông tin giá gốc (original_price) của các sản phẩm cần cập nhật
    const { data: productsList, error: prodErr } = await supabase
      .from("products")
      .select("product_id, original_price")
      .in("product_id", uniqueProductIds);

    if (prodErr) throw prodErr;
    if (!productsList || productsList.length === 0) return;

    const now = new Date();

    for (const prod of productsList) {
      const origPrice = Number(prod.original_price) || 0;

      // 2. Lấy danh sách các promotion_items liên quan đến sản phẩm này (chỉ lấy items đang active)
      const { data: pItems, error: pItemsErr } = await supabase
        .from("promotion_items")
        .select("promotion_id, status")
        .eq("product_id", prod.product_id);

      if (pItemsErr) throw pItemsErr;

      let maxDiscountAmount = 0;

      const activePItems = (pItems || []).filter(
        (item) => !item.status || item.status === "active",
      );

      if (activePItems.length > 0) {
        const promoIds = [
          ...new Set(activePItems.map((item) => item.promotion_id)),
        ];

        // 3. Lấy thông tin các chương trình khuyến mãi tương ứng (phụ thuộc vào status của promotion_items)
        const { data: promos, error: promoErr } = await supabase
          .from("promotions")
          .select("discount_type, discount_value, start_date, end_date")
          .in("promotion_id", promoIds);

        if (promoErr) throw promoErr;

        if (promos && promos.length > 0) {
          for (const promo of promos) {
            const startDate = new Date(promo.start_date);
            const endDate = new Date(promo.end_date);

            // Kiểm tra nếu thời gian hiện tại nằm trong khoảng diễn ra khuyến mãi
            if (now >= startDate && now <= endDate) {
              const dValue = Number(promo.discount_value) || 0;
              let currentDiscount = 0;

              if (promo.discount_type === "percentage") {
                currentDiscount = origPrice * (dValue / 100);
              } else if (promo.discount_type === "fixed_amount") {
                currentDiscount = dValue;
              }

              if (currentDiscount > maxDiscountAmount) {
                maxDiscountAmount = currentDiscount;
              }
            }
          }
        }
      }

      // Tính discount_price mới
      const newDiscountPrice = Math.max(
        0,
        Math.round(origPrice - maxDiscountAmount),
      );

      // 4. Cập nhật bảng products
      await supabase
        .from("products")
        .update({
          discount_price: newDiscountPrice,
          updated_at: now.toISOString(),
        })
        .eq("product_id", prod.product_id);
    }
  },

  // Lấy chi tiết 1 bản ghi promotion_item theo ID
  getPromotionItemById: async (promotion_item_id) => {
    const { data, error } = await supabase
      .from("promotion_items")
      .select("*")
      .eq("promotion_item_id", promotion_item_id)
      .maybeSingle();

    if (error) throw error;
    return data;
  },

  // Cập nhật trạng thái của 1 promotion_item theo ID
  updateSinglePromotionItemStatus: async (
    promotion_item_id,
    status,
    updated_at,
  ) => {
    const { data, error } = await supabase
      .from("promotion_items")
      .update({
        status,
        updated_at: updated_at || new Date().toISOString(),
      })
      .eq("promotion_item_id", promotion_item_id)
      .select();

    if (error) throw error;
    return data ? data[0] : null;
  },

  // Kiểm tra xem các sản phẩm trong productIds có đang thuộc khuyến mãi active nào khác hay không
  checkProductActivePromotionConflicts: async (
    productIds,
    excludePromotionId = null,
  ) => {
    if (!productIds || productIds.length === 0) return [];

    const uniqueProductIds = [
      ...new Set(productIds.map((id) => String(id).trim()).filter(Boolean)),
    ];
    if (uniqueProductIds.length === 0) return [];

    // 1. Lấy tất cả các promotion_items của các product_id này
    let query = supabase
      .from("promotion_items")
      .select("promotion_id, product_id, status")
      .in("product_id", uniqueProductIds);

    if (excludePromotionId) {
      query = query.neq("promotion_id", excludePromotionId);
    }

    const { data: items, error: itemErr } = await query;
    if (itemErr) throw itemErr;
    if (!items || items.length === 0) return [];

    // Lọc những items có status active (hoặc không có status -> mặc định active)
    const activeItems = items.filter(
      (item) => !item.status || item.status === "active",
    );
    if (activeItems.length === 0) return [];

    // 2. Lấy danh sách promotion_id và kiểm tra xem khuyến mãi tương ứng có đang ở trạng thái active hay không
    const promoIds = [...new Set(activeItems.map((item) => item.promotion_id))];
    const { data: activePromos, error: promoErr } = await supabase
      .from("promotions")
      .select("promotion_id, name, status")
      .in("promotion_id", promoIds)
      .eq("status", "active");

    if (promoErr) throw promoErr;
    if (!activePromos || activePromos.length === 0) return [];

    const activePromoMap = {};
    activePromos.forEach((p) => {
      activePromoMap[p.promotion_id] = p;
    });

    // Lọc các items thuộc về khuyến mãi đang active
    const conflictingItems = activeItems.filter(
      (item) => activePromoMap[item.promotion_id],
    );
    if (conflictingItems.length === 0) return [];

    // 3. Lấy thông tin chi tiết các sản phẩm bị xung đột để tạo thông báo đầy đủ
    const conflictingProductIds = [
      ...new Set(conflictingItems.map((item) => item.product_id)),
    ];
    const { data: productsData } = await supabase
      .from("products")
      .select("product_id, product_name")
      .in("product_id", conflictingProductIds);

    const productMap = {};
    (productsData || []).forEach((prod) => {
      productMap[prod.product_id] = prod;
    });

    // 4. Tổng hợp danh sách các xung đột
    const conflicts = conflictingItems.map((item) => {
      const promo = activePromoMap[item.promotion_id];
      const prod = productMap[item.product_id];
      return {
        product_id: item.product_id,
        product_name: prod?.product_name || item.product_id,
        promotion_id: promo.promotion_id,
        promotion_name: promo.name,
      };
    });

    return conflicts;
  },
};
