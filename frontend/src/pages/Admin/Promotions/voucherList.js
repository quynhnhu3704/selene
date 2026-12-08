export function getVoucherPhase(item, now = Date.now()) {
  if (
    item.status === "expired" ||
    (item.end_date && new Date(item.end_date).getTime() <= now)
  )
    return "expired";
  const limit = Number(item.total_quantity ?? item.max_usage);
  const used = Number(item.used_quantity ?? item.used_count ?? 0);
  if (
    ["out_of_stock", "depleted"].includes(item.status) ||
    (limit > 0 && used >= limit)
  )
    return "out_of_stock";
  if (item.start_date && new Date(item.start_date).getTime() > now)
    return "upcoming";
  return "active";
}

export function selectVouchers(
  items,
  { q = "", status = "", phase = "", sort = "default" } = {},
  now = Date.now(),
) {
  const keyword = q.trim().toLocaleLowerCase("vi");
  const selectedPhase =
    phase ||
    (["upcoming", "expired", "out_of_stock"].includes(status) ? status : "");
  const result = items
    .filter((item) => {
      if (
        keyword &&
        ![item.code, item.name].some((value) =>
          (value || "").toLocaleLowerCase("vi").includes(keyword),
        )
      )
        return false;
      const locked = ["inactive", "locked"].includes(item.status);
      if (status === "inactive" && !locked) return false;
      if (status === "active" && locked) return false;
      // The applying filter describes the date window; the tabs filter the manual switch.
      if (selectedPhase === "active") {
        return (
          (!item.start_date || new Date(item.start_date).getTime() <= now) &&
          (!item.end_date || now < new Date(item.end_date).getTime())
        );
      }
      return !selectedPhase || getVoucherPhase(item, now) === selectedPhase;
    })
    .map((item) => ({
      ...item,
      display_status: ["inactive", "locked"].includes(item.status)
        ? "inactive"
        : getVoucherPhase(item, now),
    }));
  const date = (item) => new Date(item.created_at || 0).getTime() || 0;
  const used = (item) =>
    Number(item.used_quantity ?? item.used_count ?? 0) || 0;
  const name = (item) => item.name || item.code || "";
  const comparators = {
    newest: (a, b) => date(b) - date(a),
    oldest: (a, b) => date(a) - date(b),
    usage_desc: (a, b) => used(b) - used(a),
    usage_asc: (a, b) => used(a) - used(b),
    az: (a, b) => name(a).localeCompare(name(b), "vi"),
    za: (a, b) => name(b).localeCompare(name(a), "vi"),
  };
  const compare = comparators[sort] || comparators.newest;
  return result.sort(
    (a, b) =>
      compare(a, b) ||
      String(a.voucher_id || a.code).localeCompare(
        String(b.voucher_id || b.code),
      ),
  );
}
