import { useState } from "react";
import fallbackAvatar from "../../assets/images/default-avatar.png";

export default function Avatar({ src, alt = "", className }) {
  const [failedUrl, setFailedUrl] = useState(null);
  return (
    <img
      className={className}
      src={src && src !== failedUrl ? src : fallbackAvatar}
      alt={alt}
      style={{ width: "100%", height: "100%", objectFit: "cover", borderRadius: "50%" }}
      onError={() => setFailedUrl(src)}
    />
  );
}
