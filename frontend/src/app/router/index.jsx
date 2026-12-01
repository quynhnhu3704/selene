// frontend\src\app\router\index.jsx
import { Routes, Route, Navigate, useLocation } from "react-router-dom";

import MainLayout from "../../components/layout/MainLayout";

import Home from "../../pages/Home";
import Login from "../../pages/Account/Login";
import Register from "../../pages/Account/Register";
import ProductList from "../../pages/ProductList";
import Wishlist from "../../pages/Wishlist";
import ProductDetail from "../../pages/ProductDetail";
import About from "../../pages/About";
import News from "../../pages/News";
import Collections from "../../pages/Collections";
import NewsDetail from "../../pages/News/Detail";
import GoogleSuccess from "../../pages/Account/GoogleSuccess";
import Profile from "../../pages/Account/Profile";
import Cart from "../../pages/Cart";
import Checkout from "../../pages/Checkout";
import Payment from "../../pages/Payment";
import Promotions from "../../pages/Promotions";
import Support from "../../pages/Support";
import AdminSupport from "../../pages/Admin/Support";

import Info from "../../pages/Account/Profile/pages/Info";
import Orders from "../../pages/Account/Profile/pages/Orders";
import ChangePassword from "../../pages/Account/Profile/pages/ChangePassword";
import ForgotPassword from "../../pages/Account/ForgotPassword";

import AdminLayout from "../../pages/Admin";
import AdminDashboard from "../../pages/Admin/Dashboard";
import AdminProducts from "../../pages/Admin/Products";
import AdminOrders from "../../pages/Admin/Orders";
import CreateOrder from "../../pages/Admin/Orders/pages/Create";
import OrderDetail from "../../pages/Admin/Orders/pages/Detail";
import AdminStaffs from "../../pages/Admin/Staffs";
import CreateStaff from "../../pages/Admin/Staffs/pages/Create";
import EditStaff from "../../pages/Admin/Staffs/pages/Edit";
import CreateUser from "../../pages/Admin/Users/pages/Create";
import EditUser from "../../pages/Admin/Users/pages/Edit";
import ProfilePage from "../../pages/Admin/components/ProfilePage";
import AdminUsers from "../../pages/Admin/Users";
import AdminCategories from "../../pages/Admin/Categories";
import AdminPermissions from "../../pages/Admin/Permissions";
import CreateCategory from "../../pages/Admin/Categories/pages/Create";
import CategoryPage from "../../pages/Admin/Categories/components/CategoryPage";
import EditCategory from "../../pages/Admin/Categories/pages/Edit";
import ProductPromotions from "../../pages/Admin/Promotions/ProductPromotions";
import OrderDiscounts from "../../pages/Admin/Promotions/OrderDiscounts";
import CreateVoucher from "../../pages/Admin/Promotions/pages/Create";
import EditVoucher from "../../pages/Admin/Promotions/pages/Edit";
import CreatePromotion from "../../pages/Admin/Promotions/pages/CreatePromotion";
import EditPromotion from "../../pages/Admin/Promotions/pages/EditPromotion";

import CreateProduct from "../../pages/Admin/Products/pages/Create";
import EditProduct from "../../pages/Admin/Products/pages/Edit";

function LegacyPromotionRedirect() {
  const { pathname, search, hash } = useLocation();
  const target = pathname
    .replace(/^\/admin\/khuyen-mai\/san-pham(?=\/|$)/, "/admin/uu-dai/khuyen-mai")
    .replace(/^\/admin\/khuyen-mai\/ma-giam-gia(?=\/|$)/, "/admin/uu-dai/ma-giam-gia")
    .replace(/^\/admin\/khuyen-mai\/don-hang\/?$/, "/admin/uu-dai/ma-giam-gia")
    .replace(/^\/admin\/khuyen-mai\/?$/, "/admin/uu-dai/khuyen-mai");

  return <Navigate to={`${target === pathname ? "/admin/uu-dai/khuyen-mai" : target}${search}${hash}`} replace />;
}

export default function AppRouter() {
  return (
    <Routes>
      {/* Layout chung */}
      <Route element={<MainLayout />}>
        <Route path="/" element={<Home />} />

        {/* ===== XÁC THỰC ===== */}
        <Route path="/tai-khoan/dang-nhap" element={<Login />} />
        <Route path="/tai-khoan/dang-ky" element={<Register />} />
        <Route path="/tai-khoan/quen-mat-khau" element={<ForgotPassword />} />

        {/* ===== TÀI KHOẢN ===== */}
        <Route path="/tai-khoan" element={<Profile />}>
          <Route index element={<Info />} />
          <Route path="don-hang" element={<Orders />} />
          <Route path="doi-mat-khau" element={<ChangePassword />} />
        </Route>

        {/* ===== GOOGLE CALLBACK ===== */}
        <Route path="/auth/success" element={<GoogleSuccess />} />

        {/* ===== SẢN PHẨM ===== */}
        <Route path="/yeu-thich" element={<Wishlist />} />
        <Route path="/san-pham" element={<ProductList />} />
        <Route path="/san-pham/:id" element={<ProductDetail />} />

        {/* ===== GIỎ HÀNG ===== */}
        <Route path="/gio-hang" element={<Cart />} />

        {/* ===== THANH TOÁN ===== */}
        <Route path="/thanh-toan" element={<Checkout />} />
        <Route path="/thanh-toan/qr" element={<Payment />} />

        <Route path="/ve-chung-toi" element={<About />} />
        <Route path="/tin-tuc" element={<News />} />
        <Route path="/bo-suu-tap" element={<Collections />} />
        <Route path="/tin-tuc/:slug" element={<NewsDetail />} />
        <Route path="/khuyen-mai" element={<Promotions />} />
        <Route path="/ho-tro" element={<Support />} />
      </Route>

      {/* Layout Admin */}
      <Route path="/admin" element={<AdminLayout />}>
        <Route index element={<AdminDashboard />} />
        <Route path="ho-tro" element={<AdminSupport />} />

        <Route path="san-pham" element={<AdminProducts />} />
        <Route path="san-pham/them-moi" element={<CreateProduct />} />
        <Route path="san-pham/:productId/sua" element={<EditProduct />} />

        <Route path="don-hang" element={<AdminOrders />} />
        <Route path="don-hang/them-moi" element={<CreateOrder />} />
        <Route
          path="don-hang/them"
          element={<Navigate to="/admin/don-hang/them-moi" replace />}
        />
        <Route path="don-hang/:orderId" element={<OrderDetail readOnly />} />
        <Route path="don-hang/:orderId/sua" element={<OrderDetail />} />
        <Route path="khach-hang" element={<AdminUsers />} />
        <Route path="khach-hang/them-moi" element={<CreateUser />} />
        <Route path="khach-hang/:profileId/sua" element={<EditUser />} />
        <Route
          path="khach-hang/:profileId"
          element={<ProfilePage role="customer" readOnly />}
        />
        <Route path="nhan-vien" element={<AdminStaffs />} />
        <Route path="nhan-vien/them-moi" element={<CreateStaff />} />
        <Route path="nhan-vien/:profileId/sua" element={<EditStaff />} />
        <Route
          path="nhan-vien/:profileId"
          element={<ProfilePage role="staff" readOnly />}
        />
        <Route path="danh-muc" element={<AdminCategories />} />
        <Route path="phan-quyen" element={<AdminPermissions />} />
        <Route path="danh-muc/them-moi" element={<CreateCategory />} />
        <Route path="danh-muc/:categoryId" element={<CategoryPage readOnly />} />
        <Route path="danh-muc/:categoryId/sua" element={<EditCategory />} />

        {/* ===== KHUYẾN MÃI & ƯU ĐÃI ===== */}
        <Route
          path="uu-dai"
          element={<Navigate to="/admin/uu-dai/khuyen-mai" replace />}
        />
        <Route path="uu-dai/khuyen-mai" element={<ProductPromotions />} />
        <Route
          path="uu-dai/khuyen-mai/them-moi"
          element={<CreatePromotion />}
        />
        <Route
          path="uu-dai/khuyen-mai/:promotionId/sua"
          element={<EditPromotion />}
        />
        <Route path="uu-dai/ma-giam-gia" element={<OrderDiscounts />} />
        <Route
          path="uu-dai/ma-giam-gia/them-moi"
          element={<CreateVoucher />}
        />
        <Route
          path="uu-dai/ma-giam-gia/:voucherId/sua"
          element={<EditVoucher />}
        />
        <Route
          path="khuyen-mai/*"
          element={<LegacyPromotionRedirect />}
        />
      </Route>

      {/* 404 */}
      <Route path="*" element={<Navigate to="/" />} />
    </Routes>
  );
}
