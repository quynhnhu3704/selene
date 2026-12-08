import { useEffect, useRef } from "react";
import { Carousel } from "bootstrap/dist/js/bootstrap.bundle.min.js";
import { Link } from "react-router-dom";
import { Helmet } from "react-helmet-async";
import Breadcrumb from "../../components/layout/Breadcrumb";
import { collectionLink, collections, slides } from "./data";

export default function Collections() {
  const carouselRef = useRef(null);

  useEffect(() => {
    const carousel = Carousel.getOrCreateInstance(carouselRef.current, {
      ride: "carousel",
    });
    return () => carousel.dispose();
  }, []);

  return (
    <div className="collections-page">
      <Helmet>
        <title>Bộ sưu tập | Selene</title>
        <meta
          name="description"
          content="Khám phá các bộ sưu tập thời trang được SELENE tuyển chọn theo từng chủ đề và mùa."
        />
      </Helmet>
      <Breadcrumb
        items={[{ label: "Trang chủ", path: "/" }, { label: "Bộ sưu tập" }]}
      />
      <header className="collections-heading">
        <h1>Bộ sưu tập</h1>
      </header>

      <section
        ref={carouselRef}
        id="collectionsCarousel"
        className="collections-hero carousel slide"
        data-bs-ride="carousel"
        aria-label="Bộ sưu tập mới"
        aria-roledescription="carousel"
      >
        <div className="carousel-indicators" aria-label="Chọn bộ sưu tập">
          {slides.map((item, index) => (
            <button
              key={item.title}
              type="button"
              className={index === 0 ? "active" : ""}
              data-bs-target="#collectionsCarousel"
              data-bs-slide-to={index}
              aria-label={`Xem bộ sưu tập ${item.title}`}
              aria-current={index === 0 ? "true" : undefined}
            />
          ))}
        </div>
        <div className="carousel-inner">
          {slides.map((slide, index) => (
            <div
              key={slide.title}
              className={`collections-slide carousel-item${index === 0 ? " active" : ""}`}
            >
              <div
                className="collections-hero-image"
                style={{ backgroundImage: `url("${slide.image}")` }}
                aria-hidden="true"
              />
              <div className="collections-hero-copy">
                <p className="collections-eyebrow">BỘ SƯU TẬP MỚI</p>
                <h2>{slide.title}</h2>
                <p className="collections-hero-description">
                  {slide.description}
                </p>
                <Link
                  to={collectionLink(slide.colors)}
                  className="cart-checkout-btn shop-action-btn collections-cta"
                >
                  Khám phá bộ sưu tập{" "}
                  <i className="bi bi-arrow-right" aria-hidden="true" />
                </Link>
              </div>
              <span className="collections-signature" aria-hidden="true">
                {slide.signature.map((word) => (
                  <span key={word}>{word}</span>
                ))}
              </span>
            </div>
          ))}
        </div>
      </section>

      <section
        className="collections-featured"
        aria-labelledby="collections-featured-title"
      >
        <div className="collections-section-heading">
          <h2 id="collections-featured-title">Các bộ sưu tập nổi bật</h2>
          <Link to="/san-pham" className="collections-view-all form-link-sm">
            Xem tất cả <i className="bi bi-arrow-right" aria-hidden="true" />
          </Link>
        </div>
        <div className="collections-grid">
          {collections.map((collection) => (
            <Link
              key={collection.id}
              to={collectionLink(collection.colors)}
              className="collections-card"
            >
              <span
                className={`collections-card-image collections-card-image-${collection.image}`}
                aria-hidden="true"
              />
              <div className="collections-card-copy">
                <h3>{collection.title}</h3>
                <p>{collection.description}</p>
              </div>
            </Link>
          ))}
        </div>
      </section>
    </div>
  );
}
