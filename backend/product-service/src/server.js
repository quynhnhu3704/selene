// backend\product-service\src\server.js
import express from "express";
import morgan from "morgan";
import cors from "cors";
import { config } from "./configs/index.js";
import productRoutes from "./routes/product.routes.js";
import chatbotRoutes from "./routes/chatbot.routes.js";
import { errorHandler } from "./middlewares/error.middleware.js";
import { connectRabbitMQ } from "./configs/rabbitmq.js";
import { startPromotionScheduler } from "./services/promotion.service.js";

const app = express();

// Middleware
app.use(
  cors({
    origin: (process.env.FRONTEND_URL || "http://localhost:5173").replace(
      /\/+$/,
      "",
    ),
    credentials: true,
  }),
);
app.use(express.json());
app.use(morgan("dev"));

// Routes
// Tách route chatbot khỏi các API quản lý sản phẩm hiện tại.
app.use("/chatbot", chatbotRoutes);
app.use("/", productRoutes);

// Health Check
app.get("/health", (req, res) => {
  res.json({ service: "product", status: "UP" });
});

// Error Handling
app.use(errorHandler);

app.listen(config.port, async () => {
  console.log(`Product Service running on port ${config.port}`);
  await connectRabbitMQ();
  startPromotionScheduler();
});
