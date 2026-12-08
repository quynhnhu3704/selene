// backend\auth-service\src\controllers\permission.controller.js
import * as permissionService from "../services/permission.service.js";

export const handleGetPermissionMatrix = async (req, res) => {
  try {
    const data = await permissionService.getPermissionMatrix(
      req.user.accountId,
    );
    return res.status(200).json({ status: 200, data });
  } catch (error) {
    return res.status(error.status || 500).json({
      status: error.status || 500,
      message: error.status ? error.message : "Không thể tải bảng phân quyền!",
    });
  }
};

export const handleSetRolePermission = async (req, res) => {
  try {
    const data = await permissionService.setRolePermission(
      req.user.accountId,
      req.params.roleId,
      req.params.permissionId,
      req.body?.enabled,
    );
    return res
      .status(200)
      .json({ status: 200, message: "Đã cập nhật quyền!", data });
  } catch (error) {
    return res.status(error.status || 500).json({
      status: error.status || 500,
      message: error.status ? error.message : "Không thể lưu phân quyền!",
    });
  }
};

// lấy tất cả các quyền hiện có
export const handleGetAllPermissions = async (req, res) => {
  try {
    const result = await permissionService.getAllSystemPermissions();

    // Thành công (OK -> 200)
    return res.status(200).json({
      status: 200,
      message: "Lấy danh sách tất cả các quyền thành công!",
      data: result,
    });
  } catch (error) {
    // Lỗi hệ thống không lường trước
    return res.status(500).json({
      status: 500,
      message: "Internal Server Error!",
    });
  }
};

// lấy các quyển theo accountId
export const handleGetPermissionsByAccountId = async (req, res) => {
  try {
    const { accountId } = req.params;

    if (
      String(accountId) !== String(req.user.accountId) &&
      ![1, 2].includes(Number(req.user.role_id))
    ) {
      return res.status(403).json({
        status: 403,
        message: "Bạn chỉ được xem quyền của chính mình!",
      });
    }

    if (!accountId) {
      return res.status(400).json({
        status: 400,
        message: "Vui lòng cung cấp mã tài khoản (accountId)!",
      });
    }

    const result = await permissionService.getPermissionsByAccountId(accountId);

    return res.status(200).json({
      status: 200,
      message: "Lấy danh sách quyền thành công!",
      data: result,
    });
  } catch (error) {
    if (error.status)
      return res
        .status(error.status)
        .json({ status: error.status, message: error.message });
    if (error.message.includes("không tồn tại")) {
      return res.status(404).json({
        status: 404,
        message: error.message,
      });
    }

    return res.status(500).json({
      status: 500,
      message: "Internal Server Error!",
    });
  }
};

// thêm quyền mới
export const handleCreatePermission = async (req, res) => {
  try {
    const result = await permissionService.createNewPermission(req.body);

    // Thành công (Created -> 211 hoặc 201. Ở đây dùng chuẩn 201 Created)
    return res.status(201).json({
      status: 201,
      message: "Thêm mới quyền hạn thành công!",
      data: result,
    });
  } catch (error) {
    // Nếu là lỗi nghiệp vụ được throw chủ động từ Service (400, 409)
    if (error.status) {
      return res.status(error.status).json({
        status: error.status,
        message: error.message,
      });
    }

    // Lỗi hệ thống không lường trước (Ví dụ lỗi kết nối DB, cú pháp database)
    console.error("Error at handleCreatePermission: ", error);
    return res.status(500).json({
      status: 500,
      message: "Internal Server Error!",
    });
  }
};

// cập nhật quyền
export const handleUpdatePermission = async (req, res) => {
  try {
    const { permissionId } = req.params;

    // Gọi đúng tên hàm trong Service
    const result = await permissionService.updatePermission(
      permissionId,
      req.body,
    );

    // Thành công (OK -> 200)
    return res.status(200).json({
      status: 200,
      message: "Cập nhật thông tin quyền hạn thành công!",
      data: result,
    });
  } catch (error) {
    // Trả về lỗi nghiệp vụ (404 Not Found, 409 Conflict)
    if (error.status) {
      return res.status(error.status).json({
        status: error.status,
        message: error.message,
      });
    }

    // Lỗi hệ thống không lường trước
    console.error("Error at handleUpdatePermission: ", error);
    return res.status(500).json({
      status: 500,
      message: "Internal Server Error!",
    });
  }
};

// chuyển đổi trạng thái của Permission (Toggle active <-> inactive)
export const handleTogglePermissionStatus = async (req, res) => {
  try {
    const { permissionId } = req.params;

    if (!permissionId) {
      return res.status(400).json({
        status: 400,
        message: "Vui lòng cung cấp mã quyền hạn (permissionId)!",
      });
    }

    const result = await permissionService.togglePermissionStatus(permissionId);

    return res.status(200).json({
      status: 200,
      message: "Cập nhật trạng thái quyền hạn thành công!",
      data: result,
    });
  } catch (error) {
    if (error.status) {
      return res.status(error.status).json({
        status: error.status,
        message: error.message,
      });
    }

    console.error("Error at handleTogglePermissionStatus: ", error);
    return res.status(500).json({
      status: 500,
      message: "Internal Server Error!",
    });
  }
};
