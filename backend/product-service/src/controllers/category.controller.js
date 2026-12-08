// backend\product-service\src\controllers\category.controller.js
import * as categoryService from "../services/category.service.js";

export const handleGetCategoryDetail = async (req, res) => {
  try {
    const data = await categoryService.getCategoryDetail(req.params.categoryId);
    return res.status(200).json({ status: 200, data });
  } catch (error) {
    const status = error.message.includes("Không tìm thấy") ? 404 : 500;
    return res.status(status).json({ status, message: error.message });
  }
};

// thêm category
export const handleCreateCategory = async (req, res) => {
  try {
    const { name, description, status } = req.body;

    // Gọi service xử lý logic nghiệp vụ
    const result = await categoryService.createCategory(
      {
        name,
        description,
        status,
      },
      req.file,
    );

    // Trả về response thành công đúng format của hệ thống
    return res.status(201).json({
      status: 201,
      message: "Tạo mới danh mục sản phẩm thành công!",
      data: result,
    });
  } catch (error) {
    console.error("Lỗi tại handleCreateCategory Controller:", error.message);

    // Phân tách loại lỗi (Bad Request vs Server Error)
    const isClientError =
      error.message.includes("Ảnh danh mục") ||
      error.message.includes("bắt buộc") ||
      error.message.includes("đã tồn tại");

    const status = error.status || (isClientError ? 400 : 500);
    return res.status(status).json({
      status,
      message: error.message || "Internal Server Error!",
    });
  }
};

// cập nhật category
export const handleUpdateCategory = async (req, res) => {
  try {
    const { categoryId } = req.params;
    const { name, description, status } = req.body;

    // Gọi service xử lý
    const result = await categoryService.updateCategory(
      categoryId,
      {
        name,
        description,
        status,
      },
      req.file,
    );

    return res.status(200).json({
      status: 200,
      message: "Cập nhật danh mục thành công!",
      data: result,
    });
  } catch (error) {
    console.error("Lỗi tại handleUpdateCategory Controller:", error.message);

    const isClientError =
      error.message.includes("Ảnh danh mục") ||
      error.message.includes("trống") ||
      error.message.includes("đã được sử dụng") ||
      error.message.includes("Không tìm thấy");

    const status =
      error.status ||
      (error.message.includes("Không tìm thấy")
        ? 404
        : isClientError
          ? 400
          : 500);
    return res.status(status).json({
      status,
      message: error.message || "Internal Server Error!",
    });
  }
};

// lấy danh sách
export const handleGetAllCategories = async (req, res) => {
  try {
    const { page, limit, q, status, sort } = req.query;

    // Gọi xuống service để lấy dữ liệu phân trang
    const result = await categoryService.getAllCategories({
      page,
      limit,
      q,
      status,
      sort,
    });

    // Trả về cấu trúc JSON chuẩn hệ thống của bạn
    return res.status(200).json({
      status: 200,
      message: "Lấy danh sách danh mục thành công!",
      data: result.categories,
      pagination: result.pagination,
    });
  } catch (error) {
    console.error("Lỗi tại handleGetAllCategories Controller:", error.message);
    return res.status(500).json({
      status: 500,
      message: error.message || "Internal Server Error!",
    });
  }
};

// lấy danh mục cho bộ lọc sản phẩm Admin
export const handleGetCategoriesForProductFilter = async (req, res) => {
  try {
    const categories = await categoryService.getCategoriesForProductFilter();

    return res.status(200).json({
      status: 200,
      message: "Lấy danh sách danh mục cho bộ lọc sản phẩm thành công!",
      data: categories,
    });
  } catch (error) {
    console.error(
      "Lỗi tại handleGetCategoriesForProductFilter Controller:",
      error.message,
    );
    return res.status(500).json({
      status: 500,
      message: error.message || "Internal Server Error!",
    });
  }
};

// cập nhật trạng thái của danh mục
export const handleUpdateCategoryStatus = async (req, res) => {
  try {
    const { categoryId } = req.params;

    // Gọi service xử lý
    const result = await categoryService.updateCategoryStatus(categoryId);

    return res.status(200).json({
      status: 200,
      message: "Cập nhật trạng thái danh mục thành công!",
      data: result,
    });
  } catch (error) {
    console.error(
      "Lỗi tại handleUpdateCategoryStatus Controller:",
      error.message,
    );

    const isClientError =
      error.message.includes("không được để trống") ||
      error.message.includes("Không tìm thấy");

    return res.status(isClientError ? 400 : 500).json({
      status: isClientError ? 400 : 500,
      message: error.message || "Internal Server Error!",
    });
  }
};

// Xuất danh sách danh mục ra Excel.
export const handleExportCategoriesToExcel = async (req, res) => {
  try {
    const buffer = await categoryService.generateCategoriesExcelBuffer();
    const dateStr = new Date().toISOString().split("T")[0];
    res.setHeader(
      "Content-Type",
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    );
    res.setHeader(
      "Content-Disposition",
      `attachment; filename=categories_export_${dateStr}.xlsx`,
    );
    return res.send(buffer);
  } catch (error) {
    return res.status(500).json({
      status: 500,
      message: error.message || "Không thể xuất dữ liệu danh mục!",
    });
  }
};
