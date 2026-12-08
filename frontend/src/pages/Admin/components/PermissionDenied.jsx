import { useEffect } from "react";
import { notifyPermissionDenied } from "../../../utils/adminPermissionError";

export default function PermissionDenied() {
  useEffect(() => {
    notifyPermissionDenied();
  }, []);
  return null;
}
