// backend\api-gateway\src\server.js
import express from "express";
import { createProxyMiddleware } from "http-proxy-middleware";
import morgan from "morgan";
import cors from "cors";
import dotenv from "dotenv";
import axios from "axios";
import cookieParser from "cookie-parser";
import { createAuthProxy } from "./auth-proxy.js";

dotenv.config();

const app = express();
const PORT = process.env.PORT || 8000;

// Middleware
app.use(morgan("dev")); // Logging
app.use(cookieParser()); // Kích hoạt middleware đọc Cookie

app.use(
  cors({
    origin: true,
    credentials: true,
  }),
);

// Check required env vars
const AUTH_SERVICE_URL = process.env.AUTH_SERVICE_URL;
const ORDER_SERVICE_URL = process.env.ORDER_SERVICE_URL;
const PRODUCT_SERVICE_URL = process.env.PRODUCT_SERVICE_URL;
const CHAT_SERVICE_URL =
  process.env.CHAT_SERVICE_URL || "http://127.0.0.1:8005";
const AI_SERVICE_URL = (
  process.env.AI_SERVICE_URL || "http://127.0.0.1:8006"
).replace(/\/+$/, "");

// Giữ nguyên đường dẫn Socket.IO qua Gateway, kể cả WebSocket upgrade đầu tiên.
const chatSocketProxy = createProxyMiddleware({
  target: CHAT_SERVICE_URL,
  changeOrigin: true,
});
app.use((req, res, next) => {
  if (req.path.startsWith("/api/chat/socket.io"))
    return chatSocketProxy(req, res, next);
  next();
});
app.use(
  "/api/chat",
  createProxyMiddleware({
    target: CHAT_SERVICE_URL,
    changeOrigin: true,
    pathRewrite: { "^/api/chat": "" },
    proxyTimeout: 30000,
    on: {
      error: (err, req, res) => {
        console.error(
          `Proxy Error (Chat -> ${CHAT_SERVICE_URL}):`,
          err.code || "",
          err.message,
        );
        if (res.headersSent || res.destroyed) return;
        const status = ["ETIMEDOUT", "ECONNRESET"].includes(err.code)
          ? 504
          : 502;
        res.writeHead(status, { "Content-Type": "application/json" });
        res.end(
          JSON.stringify({
            status,
            message: "Chat CSKH tạm thời không khả dụng.",
          }),
        );
      },
    },
  }),
);

if (!AUTH_SERVICE_URL || !ORDER_SERVICE_URL || !PRODUCT_SERVICE_URL) {
  console.error(
    "Missing required environment variables (AUTH_SERVICE_URL, ORDER_SERVICE_URL, PRODUCT_SERVICE_URL).",
  );
  process.exit(1);
}

// Routes - API Gateway
app.use(
  "/api/auth",
  createAuthProxy({
    target: AUTH_SERVICE_URL,
    frontendUrl: process.env.FRONTEND_URL || "http://localhost:5173",
  }),
);

app.use(
  "/api/products",
  createProxyMiddleware({
    target: PRODUCT_SERVICE_URL,
    changeOrigin: true,
    proxyTimeout: 30000,
    on: {
      error: (err, req, res) => {
        console.error("Proxy Error (Product):", err.message);
        if (res.headersSent || res.destroyed) return;
        const status = ["ETIMEDOUT", "ECONNRESET"].includes(err.code)
          ? 504
          : 502;
        res.writeHead(status, { "Content-Type": "application/json" });
        res.end(
          JSON.stringify({
            success: false,
            message: "Product Service Unavailable",
          }),
        );
      },
    },
  }),
);

// Chuyển chatbot đến ai-service (FastAPI).
app.use(
  "/api/chatbot",
  createProxyMiddleware({
    target: AI_SERVICE_URL,
    changeOrigin: true,
    pathRewrite: (path) => `/api/v1/chat${path === "/" ? "" : path}`,
    proxyTimeout: 60000, // frontend chờ 65s; ai-service tự giới hạn từng bước để trả lời trước mốc này
    on: {
      error: (err, req, res) => {
        console.error(
          `Proxy Error (Chatbot -> ${AI_SERVICE_URL}):`,
          err.code || "",
          err.message,
        );
        if (res.headersSent || res.destroyed) return;
        // ECONNREFUSED: ai-service chưa chạy; ETIMEDOUT/ECONNRESET: ai-service phản hồi quá lâu.
        const status = ["ETIMEDOUT", "ECONNRESET"].includes(err.code)
          ? 504
          : 502;
        res.writeHead(status, { "Content-Type": "application/json" });
        res.end(
          JSON.stringify({
            status,
            message: "Trợ lý ảo Selene đang tạm thời không hoạt động.",
          }),
        );
      },
    },
  }),
);

app.use(
  "/api/orders",
  createProxyMiddleware({
    target: ORDER_SERVICE_URL,
    changeOrigin: true,
    proxyTimeout: 65000,
    on: {
      error: (err, req, res) => {
        console.error("Proxy Error (Order):", err.message);
        if (res.headersSent || res.destroyed) return;
        const status = ["ETIMEDOUT", "ECONNRESET"].includes(err.code)
          ? 504
          : 502;
        res.writeHead(status, { "Content-Type": "application/json" });
        res.end(
          JSON.stringify({
            success: false,
            message: "Order Service Unavailable",
          }),
        );
      },
    },
  }),
);

// Health Check Endpoint
app.get("/health", async (req, res) => {
  const healthStatus = {
    gateway: "UP",
    auth: "DOWN",
    order: "DOWN",
  };

  try {
    const authRes = await axios.get(`${AUTH_SERVICE_URL}/health`, {
      timeout: 2000,
    });
    if (authRes.data.status === "UP") healthStatus.auth = "UP";
  } catch (error) {
    console.error("Auth service health check failed:", error.message);
  }

  try {
    const orderRes = await axios.get(`${ORDER_SERVICE_URL}/health`, {
      timeout: 2000,
    });
    if (orderRes.data.status === "UP") healthStatus.order = "UP";
  } catch (error) {
    console.error("Order service health check failed:", error.message);
  }

  res.json(healthStatus);
});

// Centralized Error Handling for Gateway
app.use((err, req, res, next) => {
  console.error("Gateway Error:", err.stack);
  res.status(500).json({
    success: false,
    message: "Internal Gateway Error",
  });
});

const server = app.listen(PORT, () => {
  console.log(`Gateway Service running on port ${PORT}`);
  console.log(`Routing /api/auth to ${AUTH_SERVICE_URL}`);
  console.log(`Routing /api/products to ${PRODUCT_SERVICE_URL}`);
  console.log(`Routing /api/orders to ${ORDER_SERVICE_URL}`);
  console.log(`Routing /api/chatbot to ${AI_SERVICE_URL}`);
});
server.on("upgrade", (req, socket, head) => {
  socket.on("error", (err) => {
    if (["ECONNRESET", "ECONNABORTED"].includes(err.code)) return;
    console.error("Gateway socket upgrade error:", err.message);
  });
  if (req.url.startsWith("/api/chat/socket.io"))
    chatSocketProxy.upgrade(req, socket, head);
  else socket.destroy();
});
