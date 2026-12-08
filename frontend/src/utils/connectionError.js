import { isPermissionError, notifyPermissionDenied } from "./adminPermissionError.js";

// Gateway/service outages are retryable; validation/auth errors and cancellations are not.
export function isConnectionError(error) {
  return Boolean(
    error?.isAxiosError &&
    error.code !== "ERR_CANCELED" &&
    ((!error.response &&
      ["ERR_NETWORK", "ECONNABORTED", "ETIMEDOUT"].includes(error.code)) ||
      error.response?.headers?.["x-selene-connection-error"] === "1" ||
      [502, 503, 504].includes(error.response?.status)),
  );
}

// Keep the original response intact and translate only the presentation of outages.
export function getAdminErrorMessage(error, fallback) {
  return isConnectionError(error)
    ? fallback
    : error?.response?.data?.message || error?.message || fallback;
}

// Permission failures use one shared toast; null suppresses inline/duplicate errors.
export function handleAdminError(error, fallback) {
  if (isPermissionError(error)) {
    notifyPermissionDenied();
    return null;
  }
  return getAdminErrorMessage(error, fallback);
}
