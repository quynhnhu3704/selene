import { io } from "socket.io-client";
import { getAccessToken } from "../utils/auth";

const getSocketUrl = () => {
  if (import.meta.env.DEV) return undefined;
  const apiUrl = import.meta.env.VITE_API_URL;
  if (!apiUrl) return undefined;
  try {
    return new URL(apiUrl).origin;
  } catch {
    return undefined;
  }
};

export const createChatSocket = () => {
  const token = getAccessToken();
  if (!token) {
    return null;
  }

  try {
    const socket = io(getSocketUrl(), {
      path: "/api/chat/socket.io",
      auth: { token },
      transports: ["websocket", "polling"],
      reconnection: true,
      reconnectionAttempts: 10,
      reconnectionDelay: 2000,
      autoConnect: true,
    });

    return socket;
  } catch (err) {
    console.warn("Lỗi khởi tạo socket chat:", err);
    return null;
  }
};


