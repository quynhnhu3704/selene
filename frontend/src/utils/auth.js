// frontend\src\utils\auth.js
export const saveLogin = ({ accessToken, user, profile }) => {
  localStorage.setItem("accessToken", accessToken);

  localStorage.setItem("user", JSON.stringify(user || profile));
  window.dispatchEvent(new Event("selene-auth-changed"));
};

export const logout = () => {
  localStorage.removeItem("accessToken");
  localStorage.removeItem("user");
  window.dispatchEvent(new Event("selene-auth-changed"));
};

// THÊM
export const getAccessToken = () => {
  return localStorage.getItem("accessToken");
};

// THÊM
export const saveAccessToken = (accessToken) => {
  localStorage.setItem("accessToken", accessToken);
};

export const isLoggedIn = () => {
  return !!localStorage.getItem("accessToken");
};

export const getUser = () => {
  const data = localStorage.getItem("user");
  return data ? JSON.parse(data) : null;
};

export const saveUser = (user) => {
  // API hồ sơ chỉ trả thông tin cá nhân, không có role/accountId của phiên đăng nhập.
  localStorage.setItem("user", JSON.stringify({ ...getUser(), ...user }));
};

export const isAdmin = () => {
  const user = getUser();
  return ["admin", "staff"].includes(user?.role?.toLowerCase());
};
