// backend\auth-service\src\controllers\searchHistory.controller.js
import * as searchHistoryService from "../services/searchHistory.service.js";

export const handleSaveSearchHistory = async (req, res) => {
  try {
    const { keyword, filters } = req.body || {};
    const saved = await searchHistoryService.saveSearchHistory(
      req.user.accountId,
      { keyword, filters },
    );

    return res.status(200).json({
      status: 200,
      message: "Lưu lịch sử tìm kiếm thành công!",
      data: saved,
    });
  } catch (error) {
    console.error("Lỗi tại handleSaveSearchHistory:", error);
    return res.status(500).json({
      status: 500,
      message: error?.message || "Internal Server Error!",
      detail: error?.details || error?.hint || null,
    });
  }
};

export const handleGetSearchHistory = async (req, res) => {
  try {
    const { limit } = req.query;
    const history = await searchHistoryService.getRecentSearchHistory(
      req.user.accountId,
      limit,
    );

    return res.status(200).json({
      status: 200,
      message: "Lấy lịch sử tìm kiếm thành công!",
      data: history,
    });
  } catch (error) {
    console.error("Lỗi tại handleGetSearchHistory:", error);
    return res.status(500).json({
      status: 500,
      message: error?.message || "Internal Server Error!",
      detail: error?.details || error?.hint || null,
    });
  }
};
