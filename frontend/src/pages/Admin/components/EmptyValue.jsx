export default function EmptyValue({ children }) {
  if (
    children !== undefined && children !== null &&
    !(typeof children === "string" && ["", "-", "—", "–"].includes(children.trim()))
  ) return children;

  return (
    <span style={{ color: "#ced4da", fontStyle: "italic", fontSize: 14, fontWeight: 400 }}>
      Chưa cập nhật
    </span>
  );
}
