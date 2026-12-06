// backend\product-service\src\models\searchHistory.model.js
import { supabase } from "../configs/supabase.js";

export const SearchHistoryModel = {
  // Lấy bản ghi tìm kiếm gần nhất của tài khoản để chống trùng lặp liên tiếp
  getLatestByAccountId: async (accountId) => {
    const { data, error } = await supabase
      .from("user_search_history")
      .select("search_id, keyword, filters_json, created_at")
      .eq("account_id", accountId)
      .order("created_at", { ascending: false })
      .limit(1)
      .maybeSingle();

    if (error) throw error;
    return data;
  },

  // Lưu lịch sử tìm kiếm / lọc sản phẩm mới
  create: async ({ accountId, keyword, filters }) => {
    const { data, error } = await supabase
      .from("user_search_history")
      .insert({
        account_id: accountId,
        keyword,
        filters_json: filters,
      })
      .select("search_id, keyword, filters_json, created_at")
      .single();

    if (error) throw error;
    return data;
  },

  // Lấy danh sách lịch sử tìm kiếm gần đây của tài khoản
  getRecentByAccountId: async (accountId, limit = 20) => {
    const { data, error } = await supabase
      .from("user_search_history")
      .select("search_id, keyword, filters_json, created_at")
      .eq("account_id", accountId)
      .order("created_at", { ascending: false })
      .limit(limit);

    if (error) throw error;
    return data || [];
  },
};
