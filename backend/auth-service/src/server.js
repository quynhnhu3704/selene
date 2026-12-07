// backend\auth-service\src\server.js
import express from "express";
import morgan from "morgan";
import cors from "cors";
import { config } from "./configs/index.js";
import authRoutes from "./routes/auth.routes.js";
import { errorHandler } from "./middlewares/error.middleware.js";
import cookieParser from "cookie-parser";
import { connectRabbitMQ } from "./configs/rabbitmq.js";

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
app.use(cookieParser());

// Routes
app.use("/", authRoutes);

// Health Check
app.get("/health", (req, res) => {
  res.json({ service: "auth", status: "UP" });
});

// Error Handling
app.use(errorHandler);

app.listen(config.port, async () => {
  console.log(`Auth Service running on port ${config.port}`);
  await connectRabbitMQ();
});
