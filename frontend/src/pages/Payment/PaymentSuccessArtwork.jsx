import logo from "../../assets/images/logo.png";

export default function PaymentSuccessArtwork() {
  return (
    <svg
      className="payment-success-artwork"
      viewBox="0 0 400 180"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="success-check" x1="0" y1="0" x2="0.6" y2="1">
          <stop stopColor="#9bdf60" />
          <stop offset="1" stopColor="#26b300" />
        </linearGradient>
        <linearGradient id="success-bag" x1="0" y1="0" x2="1" y2="1">
          <stop stopColor="#fffaf2" />
          <stop offset="1" stopColor="#ffd9ce" />
        </linearGradient>
        <linearGradient id="success-ribbon" x1="0" y1="0" x2="1" y2="1">
          <stop stopColor="#ff9a9d" />
          <stop offset="1" stopColor="#d82032" />
        </linearGradient>
        <filter
          id="success-shadow"
          x="-30%"
          y="-50%"
          width="160%"
          height="200%"
        >
          <feGaussianBlur stdDeviation="3" />
        </filter>
      </defs>
      <ellipse cx="263" cy="80" rx="67" ry="73" fill="#fdf0f7" opacity=".8" />
      <ellipse cx="78" cy="118" rx="48" ry="34" fill="#fdf0f7" opacity=".8" />
      <circle cx="159" cy="84" r="79" fill="#f3faef" opacity=".9" />
      <circle cx="159" cy="84" r="60" fill="#dff5d1" />
      <circle
        cx="159"
        cy="84"
        r="46"
        fill="url(#success-check)"
        stroke="#65c532"
        strokeWidth="3"
      />
      <path
        d="m138 85 13 13 28-29"
        fill="none"
        stroke="white"
        strokeWidth="8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <ellipse
        cx="251"
        cy="148"
        rx="50"
        ry="5"
        fill="#927f75"
        opacity=".22"
        filter="url(#success-shadow)"
      />
      <path d="m217 70 66 6 12 68-25 9-69-11Z" fill="url(#success-bag)" />
      <path d="m283 76 12 68-25 9 7-76Z" fill="#ffb5ae" />
      <path d="m270 153 9-15 4-62" fill="#f69e98" opacity=".65" />
      <path
        d="M235 78c2-33 23-36 25-5"
        fill="none"
        stroke="#a61420"
        strokeWidth="3"
        strokeLinecap="round"
      />
      <path
        d="M247 73c1-20 14-18 17 4"
        fill="none"
        stroke="#d46a63"
        strokeWidth="2"
      />
      <image
        href={logo}
        x="221"
        y="103"
        width="43"
        height="24"
        transform="rotate(10 242 115)"
      />
      <path
        d="M269 75c-28-24-35 3-1 2-2-16 24-20 17-5-3 6-11 6-16 3Z"
        fill="url(#success-ribbon)"
      />
      <path
        d="m266 76-14 21 9-3 4 6 6-23 4 22 5-5 8 3-13-22Z"
        fill="url(#success-ribbon)"
      />
      <circle cx="270" cy="76" r="4" fill="#e53745" />
      <path
        d="m73 31 9 14m-25 9 18 5"
        fill="none"
        stroke="#65cf20"
        strokeWidth="3.5"
        strokeLinecap="round"
      />
      <path
        d="m356 130 3 15m21-15-8 16m23 4-14 6"
        fill="none"
        stroke="#ff3544"
        strokeWidth="3"
        strokeLinecap="round"
      />
    </svg>
  );
}
