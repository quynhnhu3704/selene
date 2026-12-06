// backend\auth-service\src\models\wishlist.model.js
import { supabase } from "../configs/supabase.js";

export const WishlistModel = {
  getByAccountId: async (accountId) => {
    const { data, error } = await supabase
      .from("user_wishlists")
      .select("wishlist_id, product_id, created_at")
      .eq("account_id", String(accountId))
      .order("created_at", { ascending: false });

    if (error) throw error;
    return data || [];
  },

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

  add: async (accountId, productId) => {
    const { error } = await supabase
      .from("user_wishlists")
      .upsert(
        { account_id: String(accountId), product_id: String(productId) },
        { onConflict: "account_id,product_id", ignoreDuplicates: true },
      );

    if (error) throw error;
  },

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

  remove: async (accountId, productId) => {
    const { error } = await supabase
      .from("user_wishlists")
      .delete()
      .eq("account_id", String(accountId))
      .eq("product_id", String(productId));

    if (error) throw error;
  },
};
