import { toast } from "react-toastify";

export const ADMIN_PERMISSION_MESSAGE =
  "Bạn không có đủ quyền để thực hiện hành động này!";

export function isPermissionError(error) {
  return error?.response?.status === 403;
}

export function notifyPermissionDenied() {
  toast.error(ADMIN_PERMISSION_MESSAGE, {
    toastId: "admin-permission-denied",
    position: "top-right",
    theme: "light",
    autoClose: 4000,
  });
}
