// backend\product-service\src\controllers\wishlist.controller.js
import * as wishlistService from "../services/wishlist.service.js";

export const handleGetWishlist = async (req, res) => {
  try {
    const items = await wishlistService.getWishlist(req.user.accountId);
    return res.status(200).json({
      status: 200,
      message: "Lấy danh sách yêu thích thành công!",
      data: items,
    });
  } catch (error) {
    console.error("Lỗi tại handleGetWishlist:", error);
    return res.status(500).json({
      status: 500,
      message: error?.message || "Internal Server Error!",
      detail: error?.details || error?.hint || null,
    });
  }
};

export const handleToggleWishlist = async (req, res) => {
  try {
    const { product_id } = req.body || {};
    const result = await wishlistService.toggleWishlist(
      req.user.accountId,
      product_id,
    );
    return res.status(200).json({
      status: 200,
      message:
        result.action === "added"
          ? "Đã thêm vào danh sách yêu thích!"
          : "Đã xóa khỏi danh sách yêu thích!",
      data: result,
    });
  } catch (error) {
    console.error("Lỗi tại handleToggleWishlist:", error);
    const msg = error?.message || "";
    const isClientError =
      msg.includes("Thiếu mã sản phẩm") ||
      msg.includes("không tồn tại");
    return res.status(isClientError ? 400 : 500).json({
      status: isClientError ? 400 : 500,
      message: msg || "Internal Server Error!",
      detail: error?.details || error?.hint || null,
    });
  }
};

export const handleMergeWishlist = async (req, res) => {
  try {
    const { product_ids } = req.body || {};
    const items = await wishlistService.mergeWishlist(
      req.user.accountId,
      product_ids,
    );
    return res.status(200).json({
      status: 200,
      message: "Đồng bộ danh sách yêu thích thành công!",
      data: items,
    });
  } catch (error) {
    console.error("Lỗi tại handleMergeWishlist:", error);
    return res.status(500).json({
      status: 500,
      message: error?.message || "Internal Server Error!",
      detail: error?.details || error?.hint || null,
    });
  }
};
