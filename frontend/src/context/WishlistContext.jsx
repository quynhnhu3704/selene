import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { isLoggedIn } from "../utils/auth";
import {
  getWishlistApi,
  mergeWishlistApi,
  toggleWishlistApi,
} from "../services/product.service";

const WishlistContext = createContext();
const STORAGE_KEY = "selene-wishlist";

function readWishlist() {
  try {
    const items = JSON.parse(localStorage.getItem(STORAGE_KEY));
    return Array.isArray(items)
      ? items.filter((item) => item && typeof item.product_id === "string")
      : [];
  } catch {
    return [];
  }
}

export function WishlistProvider({ children }) {
  const [wishlist, setWishlist] = useState(readWishlist);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(wishlist));
    } catch {
      // Vẫn cho phép yêu thích trong phiên khi trình duyệt không cho lưu trữ.
    }
  }, [wishlist]);

  const syncWishlistFromServer = useCallback(async () => {
    if (!isLoggedIn()) return;

    try {
      const localItems = readWishlist();
      const localIds = localItems.map((item) => item.product_id);
      const res =
        localIds.length > 0
          ? await mergeWishlistApi(localIds)
          : await getWishlistApi();

      if (Array.isArray(res?.data)) {
        setWishlist(res.data);
      }
    } catch (error) {
      console.error(
        "Không thể đồng bộ wishlist với máy chủ:",
        error?.message || error,
      );
    }
  }, []);

  useEffect(() => {
    syncWishlistFromServer();

    const handleAuthChanged = () => {
      if (isLoggedIn()) {
        syncWishlistFromServer();
      } else {
        setWishlist([]);
      }
    };

    window.addEventListener("selene-auth-changed", handleAuthChanged);
    return () => {
      window.removeEventListener("selene-auth-changed", handleAuthChanged);
    };
  }, [syncWishlistFromServer]);

  const isFavorite = (id) =>
    wishlist.some((item) => item.product_id === String(id));

  const toggleWishlist = async (product) => {
    const id = String(product.product_id);
    const snapshot = wishlist;
    const exists = snapshot.some((item) => item.product_id === id);

    setWishlist((items) =>
      items.some((item) => item.product_id === id)
        ? items.filter((item) => item.product_id !== id)
        : [
            ...items,
            {
              product_id: id,
              product_name: product.product_name,
              image_url: product.image_url || product.images?.[0],
              second_image_url: product.second_image_url,
              discount_price: product.discount_price,
              original_price: product.original_price,
            },
          ],
    );

    if (!isLoggedIn()) return;

    try {
      await toggleWishlistApi(id);
    } catch (error) {
      console.error(
        "Lỗi cập nhật wishlist trên máy chủ:",
        error?.message || error,
      );
      // Khôi phục lại trạng thái trước đó nếu đồng bộ server thất bại
      setWishlist((current) =>
        exists
          ? current.some((item) => item.product_id === id)
            ? current
            : snapshot
          : current.filter((item) => item.product_id !== id),
      );
    }
  };

  return (
    <WishlistContext.Provider value={{ wishlist, isFavorite, toggleWishlist }}>
      {children}
    </WishlistContext.Provider>
  );
}

// Giữ provider và hook chung file theo CartContext của dự án.
// eslint-disable-next-line react-refresh/only-export-components
export function useWishlist() {
  return useContext(WishlistContext);
}
