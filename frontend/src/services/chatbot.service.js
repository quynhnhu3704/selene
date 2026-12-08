import http from "./http";
import { getGuestSearchHistory } from "./product.service";

const API_BASE = import.meta.env.DEV ? "/api" : import.meta.env.VITE_API_URL;

function buildGuestContext() {
  try {
    const rawWishlist = JSON.parse(
      localStorage.getItem("selene-wishlist") || "[]",
    );
    const wishlistItems = Array.isArray(rawWishlist) ? rawWishlist : [];
    const wishlist_ids = wishlistItems
      .map((item) => String(item?.product_id || "").trim())
      .filter(Boolean)
      .slice(0, 30);
    const wishlist_names = wishlistItems
      .map((item) => String(item?.product_name || "").trim())
      .filter(Boolean)
      .slice(0, 30);

    const recent_searches = getGuestSearchHistory()
      .slice(0, 20)
      .map((item) => ({
        keyword: String(item?.keyword || "").trim(),
        filters:
          item?.filters && typeof item.filters === "object" ? item.filters : {},
      }))
      .filter((item) => item.keyword || Object.keys(item.filters).length > 0);

    if (
      !wishlist_ids.length &&
      !wishlist_names.length &&
      !recent_searches.length
    ) {
      return null;
    }
    return { wishlist_ids, wishlist_names, recent_searches };
  } catch {
    return null;
  }
}

/**
 * Gửi câu hỏi tới AI Service qua API Gateway (/api/chatbot -> /api/v1/chat).
 */
export const sendMessageToBot = async ({
  message = "",
  images = [],
  history = [],
  top_k = 5,
  user_id,
  session_id,
  guest_context,
  anchor_product_id,
  styling_state,
}) => {
  const payload = {
    message,
    history,
    top_k,
    ...(anchor_product_id ? { anchor_product_id: String(anchor_product_id) } : {}),
    ...(styling_state ? { styling_state } : {}),
  };
  if (Array.isArray(images) && images.length > 0) {
    payload.images = images;
  }
  if (user_id) {
    payload.user_id = String(user_id);
  } else {
    const resolvedGuestContext = guest_context || buildGuestContext();
    if (resolvedGuestContext) {
      payload.guest_context = resolvedGuestContext;
    }
  }
  if (session_id) payload.session_id = String(session_id);

  const res = await http.post("/chatbot", payload, {
    withCredentials: false,
    timeout: 65000,
  });

  return res.data;
};

/**
 * Thông báo kết thúc phiên chat AI để backend chạy tóm tắt ngữ cảnh ngay.
 */
export const endBotSession = async ({ session_id, user_id, messages = [] }) => {
  if (!session_id) return null;
  const payload = { session_id: String(session_id) };
  if (user_id) payload.user_id = String(user_id);
  if (Array.isArray(messages) && messages.length > 0) {
    payload.messages = messages;
  }

  const res = await http.post("/chatbot/end-session", payload, {
    withCredentials: false,
    timeout: 10000,
  });
  return res.data;
};

/**
 * Gửi tín hiệu kết thúc phiên khi người dùng đóng tab/rời trang bằng sendBeacon.
 */
export const sendBotEndSessionBeacon = ({
  session_id,
  user_id,
  messages = [],
}) => {
  if (
    !session_id ||
    typeof navigator === "undefined" ||
    !navigator.sendBeacon
  ) {
    return false;
  }
  const payload = { session_id: String(session_id) };
  if (user_id) payload.user_id = String(user_id);
  if (Array.isArray(messages) && messages.length > 0) {
    payload.messages = messages;
  }
  const blob = new Blob([JSON.stringify(payload)], {
    type: "application/json",
  });
  return navigator.sendBeacon(`${API_BASE}/chatbot/end-session`, blob);
};
