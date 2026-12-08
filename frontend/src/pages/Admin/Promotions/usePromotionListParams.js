import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";

export default function usePromotionListParams() {
  const [params, setParams] = useSearchParams();
  const pageParam = Number(params.get("page"));
  const updateFilters = useCallback(
    (changes) => {
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          for (const [key, value] of Object.entries(changes)) {
            if (
              !value ||
              (key === "sort" && value === "default") ||
              (key === "page" && value === 1)
            ) {
              next.delete(key);
            } else {
              next.set(key, String(value));
            }
          }
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );

  return {
    phase: params.get("phase") || "",
    q: params.get("q") || "",
    status: params.get("status") || "",
    sort: params.get("sort") || "default",
    page: Number.isSafeInteger(pageParam) && pageParam > 0 ? pageParam : 1,
    updateFilters,
  };
}
