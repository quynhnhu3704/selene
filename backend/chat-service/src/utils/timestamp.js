const NAIVE_ISO_TIMESTAMP_RE =
  /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;

/**
 * Chuẩn hóa chuỗi thời gian từ DB về ISO-8601 UTC (có hậu tố Z)
 * để tránh trường hợp cột timestamp without time zone bị client hiểu nhầm là giờ địa phương.
 */
export function normalizeUtcTimestamp(value) {
  if (value === null || value === undefined || value === "") {
    return value ?? null;
  }

  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value.toISOString();
  }

  const trimmed = String(value).trim();
  if (!trimmed) return null;

  if (NAIVE_ISO_TIMESTAMP_RE.test(trimmed)) {
    return `${trimmed.replace(" ", "T")}Z`;
  }

  return trimmed;
}
