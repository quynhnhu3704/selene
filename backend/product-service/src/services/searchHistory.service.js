// backend\product-service\src\services\searchHistory.service.js
import { SearchHistoryModel } from "../models/searchHistory.model.js";

function normalizeFilters(rawFilters) {
  if (
    !rawFilters ||
    typeof rawFilters !== "object" ||
    Array.isArray(rawFilters)
  ) {
    return {};
  }

  const normalized = {};
  for (const key of ["categories", "sizes", "colors"]) {
    if (Array.isArray(rawFilters[key])) {
      const cleaned = [
        ...new Set(
          rawFilters[key]
            .map((item) => String(item || "").trim())
            .filter(Boolean),
        ),
      ];
      if (cleaned.length > 0) normalized[key] = cleaned;
    }
  }

  for (const key of ["minPrice", "maxPrice"]) {
    const val = rawFilters[key];
    if (val !== null && val !== undefined && val !== "") {
      const num = Number(val);
      if (Number.isFinite(num) && num >= 0) {
        normalized[key] = num;
      }
    }
  }

  return normalized;
}

export const saveSearchHistory = async (
  accountId,
  { keyword = "", filters = {} } = {},
) => {
  const cleanKeyword = String(keyword || "")
    .trim()
    .slice(0, 200);
  const cleanFilters = normalizeFilters(filters);

  if (!cleanKeyword && Object.keys(cleanFilters).length === 0) {
    return null;
  }

  const latest = await SearchHistoryModel.getLatestByAccountId(accountId);
  if (
    latest &&
    String(latest.keyword || "")
      .trim()
      .toLowerCase() === cleanKeyword.toLowerCase() &&
    JSON.stringify(latest.filters_json || {}) === JSON.stringify(cleanFilters)
  ) {
    return latest;
  }

  return SearchHistoryModel.create({
    accountId,
    keyword: cleanKeyword,
    filters: cleanFilters,
  });
};

export const getRecentSearchHistory = async (accountId, limit = 20) => {
  const parsedLimit = Math.min(Math.max(Number(limit) || 20, 1), 50);
  return SearchHistoryModel.getRecentByAccountId(accountId, parsedLimit);
};
