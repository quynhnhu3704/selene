// backend\auth-service\src\models\searchHistory.model.js
import { supabase } from "../configs/supabase.js";

export const SearchHistoryModel = {
  getLatestByAccountId: async (accountId) => {
    const { data, error } = await supabase
      .from("user_search_history")
      .select("search_id, keyword, filters_json, created_at")
      .eq("account_id", String(accountId))
      .order("created_at", { ascending: false })
      .limit(1)
      .maybeSingle();

    if (error) throw error;
    return data;
  },

  create: async ({ accountId, keyword, filters }) => {
    const { data, error } = await supabase
      .from("user_search_history")
      .insert({
        account_id: String(accountId),
        keyword,
        filters_json: filters,
      })
      .select("search_id, keyword, filters_json, created_at")
      .single();

    if (error) throw error;
    return data;
  },

  getRecentByAccountId: async (accountId, limit = 20) => {
    const { data, error } = await supabase
      .from("user_search_history")
      .select("search_id, keyword, filters_json, created_at")
      .eq("account_id", String(accountId))
      .order("created_at", { ascending: false })
      .limit(limit);

    if (error) throw error;
    return data || [];
  },
};
