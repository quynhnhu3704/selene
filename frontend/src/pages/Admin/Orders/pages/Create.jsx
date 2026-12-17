import PermissionDenied from "../../components/PermissionDenied";
import ConnectionErrorState from "../../components/ConnectionErrorState";
import {
  isConnectionError,
  handleAdminError,
} from "../../../../utils/connectionError";
import MoneyInput from "../../components/MoneyInput";
import Address from "../../../../components/common/Address";
import AdminSaveButton from "../../components/AdminSaveButton";
import AdminSelect from "../../components/AdminSelect";
import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import { toast } from "react-toastify";
import { getAdminCustomers } from "../../../../services/user.service";
import {
  getProducts,
  getProductById,
} from "../../../../services/product.service";
import { createAdminOrder } from "../../../../services/order.service";
import { getUser } from "../../../../utils/auth";
import { PAYMENT_METHODS, fmtVND } from "../constants";
import defaultImage from "../../../../assets/images/default-product.png";

export default function CreateOrder() {
  const navigate = useNavigate();
  const [form, setForm] = useState({
    account_id: "",
    recipient_name: "",
    recipient_phone: "",
    recipient_address: "",
    payment_method: "cod",
    shipping_fee: 0,
    total_discount_price: 0,
  });
  const [customerQuery, setCustomerQuery] = useState("");
  const [customers, setCustomers] = useState([]);
  const [customerSearchState, setCustomerSearchState] = useState("loading");
  const [customerConnectionError, setCustomerConnectionError] = useState(false);
  const [customerRevision, setCustomerRevision] = useState(0);
  const [selectedCustomer, setSelectedCustomer] = useState(null);
  const [productQuery, setProductQuery] = useState("");
  const [products, setProducts] = useState([]);
  const [productSearchState, setProductSearchState] = useState("loading");
  const [productConnectionError, setProductConnectionError] = useState(false);
  const [productRevision, setProductRevision] = useState(0);
  const [product, setProduct] = useState(null);
  const [items, setItems] = useState([]);
  const [saving, setSaving] = useState(false);
  const [selectedProductId, setSelectedProductId] = useState("");
  const productRequest = useRef(0);
  const [error, setError] = useState("");
  const user = getUser();
  const canCreate =
    ["admin", "staff"].includes(user?.role);
  useEffect(() => {
    if (!canCreate) return;
    let current = true;
    const timer = setTimeout(() => {
      setCustomerSearchState("loading");
      setCustomerConnectionError(false);
      getAdminCustomers({
        q: customerQuery,
        status: "active",
        limit: 100,
        include_order_counts: false,
      })
        .then(({ data }) => {
          if (current) {
            setCustomers(data.data);
            setCustomerSearchState("ready");
          }
        })
        .catch((err) => {
          if (current) {
            setCustomers([]);
            setCustomerSearchState("error");
            if (isConnectionError(err)) {
              setCustomerConnectionError(true);
              return;
            }
            toast.error(
              handleAdminError(err, "Không thể tải khách hàng!"),
            );
          }
        });
    }, 250);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [customerQuery, canCreate, customerRevision]);
  useEffect(() => {
    if (!canCreate) return;
    let current = true;
    const timer = setTimeout(() => {
      setProductSearchState("loading");
      setProductConnectionError(false);
      getProducts({ q: productQuery.trim(), limit: 100 })
        .then(({ data }) => {
          if (current) {
            setProducts(data);
            setProductSearchState("ready");
          }
        })
        .catch((err) => {
          if (current) {
            setProducts([]);
            setProductSearchState("error");
            if (isConnectionError(err)) {
              setProductConnectionError(true);
              return;
            }
            toast.error(handleAdminError(err, "Không thể tải sản phẩm!"));
          }
        });
    }, 250);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [productQuery, canCreate, productRevision]);
  const change = (key, value) =>
    setForm((previous) => ({ ...previous, [key]: value }));
  const chooseCustomer = (customer) => {
    setSelectedCustomer(customer || null);
    setForm((previous) => ({
      ...previous,
      account_id: customer?.account_id || "",
      profile_id: customer?.profile_id || "",
      recipient_name: customer?.full_name || "",
      recipient_phone: customer?.phone_number || "",
    }));
    setCustomerQuery("");
  };
  const selectProduct = async (id) => {
    const request = ++productRequest.current;
    setSelectedProductId(id);
    setProduct(null);
    if (!id) return;
    try {
      const { data } = await getProductById(id);
      if (request === productRequest.current) {
        // Keep the ID used to fetch this product with its snapshot.
        setProduct({ ...data, product_id: id });
      }
    } catch (err) {
      if (request === productRequest.current) {
        setSelectedProductId("");
        toast.error(handleAdminError(err, "Không thể tải biến thể sản phẩm!"));
      }
    }
  };
  const addItem = (variant) => {
    if (items.some((item) => item.variant_id === variant.variant_id)) return;
    setItems([
      ...items,
      {
        ...variant,
        product_id: product.product_id,
        product_name: product.product_name,
        image_url: product.images?.[0] || defaultImage,
        unit_price: Number(
          product.discount_price || product.original_price || 0,
        ),
        quantity: 1,
      },
    ]);
  };
  const subtotal = items.reduce(
    (sum, item) => sum + item.unit_price * Number(item.quantity),
    0,
  );
  const submit = async (event) => {
    event.preventDefault();
    if (saving || !canCreate) return;
    if (!items.length) {
      setError("Vui lòng thêm ít nhất một sản phẩm!");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const { data } = await createAdminOrder({
        ...form,
        shipping_fee: Number(form.shipping_fee),
        total_discount_price: Number(form.total_discount_price),
        order_items: items.map(({ variant_id, quantity }) => ({
          variant_id,
          quantity: Number(quantity),
        })),
      });
      toast.success("Tạo đơn hàng thành công!");
      navigate(`/admin/don-hang/${encodeURIComponent(data.order_id)}`);
    } catch (err) {
      setError(handleAdminError(err, "Không thể tạo đơn hàng!"));
    } finally {
      setSaving(false);
    }
  };
  if (!canCreate)
    return (
      <>
        <Helmet>
          <title>Thêm đơn hàng | Selene</title>
        </Helmet>
        <PermissionDenied />
      </>
    );
  return (
    <>
      <Helmet>
        <title>Thêm đơn hàng | Selene</title>
      </Helmet>
      <div className="adm-form-head adm-page-head">
        <div className="adm-page-title">Thêm đơn hàng</div>
        <div className="d-flex flex-wrap gap-2">
          <Link className="form-btn btn btn-outline-dark" to="/admin/don-hang">
            <i className="bi bi-arrow-left me-2" aria-hidden="true" />
            Quay lại
          </Link>
          <AdminSaveButton
            type="submit"
            form="create-order-form"
            disabled={!items.length}
            saving={saving}
          >
            Thêm mới
          </AdminSaveButton>
        </div>
      </div>
      <form onSubmit={submit} id="create-order-form">
        {error && (
          <div role="alert" className="alert alert-danger">
            {error}
          </div>
        )}
        <fieldset disabled={saving}>
          <section className="edit-section">
            <h2 className="edit-section-title">Thông tin người nhận</h2>
            <div className="row g-3 gx-4">
              <div className="col-md-6">
                <label className="form-label" htmlFor="customer-search">
                  Tìm khách hàng
                </label>
                <input
                  id="customer-search"
                  className="form-control"
                  value={customerQuery}
                  onChange={(e) => {
                    setCustomerQuery(e.target.value);
                    setCustomerSearchState("loading");
                  }}
                  placeholder="Tên, email hoặc số điện thoại"
                />
              </div>
              <div className="col-md-6">
                <label className="form-label" htmlFor="customer">
                  Khách hàng <span className="text-danger">*</span>
                </label>
                <AdminSelect
                  id="customer"
                  required
                  disabled={customerSearchState !== "ready"}
                  value={form.account_id}
                  onChange={(e) => {
                    const customer = [selectedCustomer, ...customers].find(
                      (row) => row?.account_id === e.target.value,
                    );
                    chooseCustomer(customer);
                  }}
                >
                  <option value="">
                    {customerSearchState === "loading"
                      ? "Đang tìm khách hàng..."
                      : customerSearchState === "error"
                        ? "Không thể tải khách hàng"
                        : customers.length === 0
                          ? "Không tìm thấy khách hàng"
                          : "Chọn khách hàng"}
                  </option>
                  {form.account_id &&
                    !customers.some(
                      (row) => row.account_id === form.account_id,
                    ) && (
                      <option value={form.account_id}>
                        {form.recipient_name}
                      </option>
                    )}
                  {customers.map((row) => (
                    <option key={row.account_id} value={row.account_id}>
                      {row.full_name} — {row.email || row.phone_number}
                    </option>
                  ))}
                </AdminSelect>
                {customerConnectionError && (
                  <ConnectionErrorState
                    message="Không thể tải danh sách khách hàng!"
                    onRetry={() => setCustomerRevision((value) => value + 1)}
                  />
                )}
              </div>
              {[
                ["recipient_name", "Người nhận", "text"],
                ["recipient_phone", "Số điện thoại", "tel"],
                ["recipient_address", "Địa chỉ nhận hàng", "text"],
              ].map(([key, label, type]) => (
                <div
                  key={key}
                  className={
                    key === "recipient_address" ? "col-12" : "col-md-6"
                  }
                >
                  <label
                    htmlFor={key}
                    className={
                      key === "recipient_address"
                        ? "edit-section-title adm-create-order-address-title"
                        : "form-label"
                    }
                  >
                    {label}
                    {key !== "recipient_address" && (
                      <span className="text-danger"> *</span>
                    )}
                  </label>
                  {key === "recipient_address" ? (
                    <Address
                      required
                      initialAddress={form.recipient_address || ""}
                      onChange={(address) =>
                        change("recipient_address", address)
                      }
                    />
                  ) : (
                    <input
                      id={key}
                      className="form-control"
                      required
                      type={type}
                      placeholder={
                        key === "recipient_name"
                          ? "Nhập họ và tên người nhận"
                          : "Nhập số điện thoại người nhận"
                      }
                      pattern={type === "tel" ? "0[0-9]{9}" : undefined}
                      value={form[key]}
                      onChange={(e) => change(key, e.target.value)}
                    />
                  )}
                </div>
              ))}
            </div>
          </section>
          <section className="edit-section">
            <h2 className="edit-section-title">Sản phẩm trong đơn</h2>
            <div className="row g-3 gx-4">
              <div className="col-md-6">
                <label htmlFor="product-search" className="form-label">
                  Tìm sản phẩm
                </label>
                <input
                  id="product-search"
                  className="form-control"
                  placeholder="Nhập tên hoặc mã sản phẩm"
                  value={productQuery}
                  onChange={(e) => {
                    setProductQuery(e.target.value);
                    setProductSearchState("loading");
                    setProducts([]);
                    ++productRequest.current;
                    setSelectedProductId("");
                    setProduct(null);
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      if (
                        productSearchState === "ready" &&
                        products.length === 1
                      ) {
                        selectProduct(products[0].product_id);
                      }
                    }
                  }}
                />
              </div>
              <div className="col-md-6">
                <label htmlFor="product" className="form-label">
                  Chọn sản phẩm
                </label>
                <AdminSelect
                  id="product"
                  disabled={
                    productSearchState !== "ready" || products.length === 0
                  }
                  value={selectedProductId}
                  onChange={(e) => selectProduct(e.target.value)}
                >
                  <option value="">
                    {productSearchState === "loading"
                      ? "Đang tìm sản phẩm..."
                      : productSearchState === "error"
                        ? "Không thể tải sản phẩm"
                        : products.length === 0
                          ? "Không tìm thấy sản phẩm"
                          : "Chọn sản phẩm"}
                  </option>
                  {products.map((row) => (
                    <option key={row.product_id} value={row.product_id}>
                      {row.product_name}
                    </option>
                  ))}
                </AdminSelect>
                {productConnectionError && (
                  <ConnectionErrorState
                    message="Không thể tải danh sách sản phẩm!"
                    onRetry={() => setProductRevision((value) => value + 1)}
                  />
                )}
              </div>
              {product && (
                <div className="col-12">
                  <div className="form-label">Phân loại đã chọn</div>
                  <div className="d-flex gap-3 flex-wrap">
                    {product.variants?.map((variant) => {
                      const selected = items.some(
                        (item) => item.variant_id === variant.variant_id,
                      );
                      return (
                        <button
                          type="button"
                          className="form-btn btn btn-outline-danger fw-semibold px-4 rounded-pill adm-order-variant"
                          key={variant.variant_id}
                          aria-pressed={selected}
                          disabled={
                            Number(variant.stock_quantity) < 1 || selected
                          }
                          onClick={() => addItem(variant)}
                        >
                          <i className="bi bi-tag" aria-hidden="true" />
                          <span>
                            {[variant.color, variant.size]
                              .filter(Boolean)
                              .map((value, index) => (
                                <Fragment key={index}>
                                  {index > 0 && (
                                    <i
                                      className="bi bi-dash mx-1"
                                      aria-hidden="true"
                                    />
                                  )}
                                  {value}
                                </Fragment>
                              ))}
                          </span>
                          <span className="adm-order-variant-stock">
                            Còn {variant.stock_quantity}
                          </span>
                          <i
                            className={`bi ${selected ? "bi-check-lg" : "bi-plus-lg"}`}
                            aria-hidden="true"
                          />
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
              <div className="col-12">
                <div className="adm-table-wrap table-responsive">
                  <table className="table adm-table adm-create-order-table mb-0">
                    <thead>
                      <tr>
                        <th className="text-center" aria-label="Số thứ tự" />
                        <th>Sản phẩm</th>
                        <th className="text-end">Đơn giá</th>
                        <th className="text-center">Số lượng</th>
                        <th className="text-end">Thành tiền</th>
                        <th className="position-relative">
                          <span className="visually-hidden">Thao tác</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((item, index) => (
                        <tr key={item.variant_id}>
                          <td className="text-center">
                            <span className="adm-stt">{index + 1}</span>
                          </td>
                          <td>
                            <div className="adm-cell">
                              <Link
                                to={`/san-pham/${item.product_id}`}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="adm-link"
                                aria-label={item.product_name}
                              >
                                <img
                                  className="adm-thumb"
                                  src={item.image_url}
                                  alt=""
                                  onError={(event) => {
                                    if (
                                      event.currentTarget.getAttribute(
                                        "src",
                                      ) !== defaultImage
                                    ) {
                                      event.currentTarget.src = defaultImage;
                                    }
                                  }}
                                />
                              </Link>
                              <div>
                                <Link
                                  to={`/san-pham/${item.product_id}`}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="adm-link"
                                >
                                  <div className="adm-name">
                                    {item.product_name}
                                  </div>
                                </Link>
                                <div className="adm-order-options">
                                  {item.color && (
                                    <span className="adm-order-option">
                                      {item.color}
                                    </span>
                                  )}
                                  {item.size && (
                                    <span className="adm-order-option">
                                      {item.size}
                                    </span>
                                  )}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="text-end text-nowrap adm-price">
                            {fmtVND(item.unit_price)}
                          </td>
                          <td>
                            <input
                              className="form-control text-center mx-auto adm-order-quantity"
                              style={{ width: 100 }}
                              aria-label={`Số lượng ${item.product_name} ${item.color} ${item.size}`}
                              required
                              type="number"
                              placeholder="Số lượng"
                              min="1"
                              max={item.stock_quantity}
                              step="1"
                              value={item.quantity}
                              onChange={(e) =>
                                setItems(
                                  items.map((row) =>
                                    row.variant_id === item.variant_id
                                      ? { ...row, quantity: e.target.value }
                                      : row,
                                  ),
                                )
                              }
                            />
                          </td>
                          <td className="text-end text-nowrap adm-price">
                            {fmtVND(item.unit_price * Number(item.quantity))}
                          </td>
                          <td className="text-end">
                            <button
                              type="button"
                              className="adm-action-btn lock ms-auto"
                              aria-label={`Xóa ${item.product_name}`}
                              onClick={() =>
                                setItems(
                                  items.filter(
                                    (row) => row.variant_id !== item.variant_id,
                                  ),
                                )
                              }
                            >
                              <i className="bi bi-trash" />
                            </button>
                          </td>
                        </tr>
                      ))}
                      {!items.length && (
                        <tr>
                          <td colSpan="6" className="text-center text-muted">
                            Chọn sản phẩm và biến thể để thêm vào đơn.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </section>
          <section className="edit-section">
            <h2 className="edit-section-title">Thanh toán</h2>
            <div className="row g-3 gx-4">
              <div className="col-md-4">
                <label className="form-label" htmlFor="payment_method">
                  Thanh toán
                </label>
                <AdminSelect
                  id="payment_method"
                  value={form.payment_method}
                  onChange={(e) => change("payment_method", e.target.value)}
                >
                  {PAYMENT_METHODS.map((method) => (
                    <option key={method.key} value={method.key}>
                      {method.label}
                    </option>
                  ))}
                </AdminSelect>
              </div>
              {[
                ["shipping_fee", "Phí vận chuyển"],
                ["total_discount_price", "Giảm giá"],
              ].map(([key, label]) => (
                <div className="col-md-4" key={key}>
                  <label className="form-label" htmlFor={key}>
                    {label}
                  </label>
                  <MoneyInput
                    id={key}
                    className="form-control"
                    required
                    min="0"
                    max={key === "total_discount_price" ? subtotal : undefined}
                    value={form[key]}
                    onChange={(e) => change(key, e.target.value)}
                  />
                </div>
              ))}
              <div className="col-12 text-end">
                <p className="fw-bold">
                  Tổng tiền:{" "}
                  {fmtVND(
                    subtotal -
                      Number(form.total_discount_price) +
                      Number(form.shipping_fee),
                  )}
                </p>
              </div>
            </div>
          </section>
        </fieldset>
      </form>
    </>
  );
}
