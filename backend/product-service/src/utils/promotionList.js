export function promotionPhase(promo, now = Date.now()) {
  if (
    ["expired", "ended"].includes(promo.status) ||
    (promo.end_date && new Date(promo.end_date).getTime() <= now)
  )
    return "expired";
  if (
    promo.status === "out_of_stock" ||
    (Number(promo.quantity_limit) > 0 &&
      Number(promo.used_quantity) >= Number(promo.quantity_limit))
  )
    return "out_of_stock";
  if (promo.start_date && new Date(promo.start_date).getTime() > now)
    return "upcoming";
  return "active";
}

export function selectPromotions(promotions, filters = {}, now = Date.now()) {
  const phases = ["expired", "out_of_stock", "upcoming"];
  const phase =
    filters.phase || (phases.includes(filters.status) ? filters.status : "");
  const result = promotions
    .filter((promo) => {
      const locked = ["inactive", "paused"].includes(promo.status);
      if (filters.status === "inactive" && !locked) return false;
      if (filters.status === "active" && locked) return false;
      // The applying filter describes the date window; the tabs filter the manual switch.
      if (phase === "active") {
        return (
          (!promo.start_date || new Date(promo.start_date).getTime() <= now) &&
          (!promo.end_date || now < new Date(promo.end_date).getTime())
        );
      }
      return !phase || promotionPhase(promo, now) === phase;
    })
    .map((promo) => ({
      ...promo,
      display_status: ["inactive", "paused"].includes(promo.status)
        ? "inactive"
        : promotionPhase(promo, now),
    }));
  const dateValue = (value) => new Date(value || 0).getTime() || 0;
  const comparators = {
    newest: (a, b) => dateValue(b.created_at) - dateValue(a.created_at),
    oldest: (a, b) => dateValue(a.created_at) - dateValue(b.created_at),
    usage_desc: (a, b) =>
      (Number(b.used_quantity) || 0) - (Number(a.used_quantity) || 0),
    usage_asc: (a, b) =>
      (Number(a.used_quantity) || 0) - (Number(b.used_quantity) || 0),
    az: (a, b) => (a.name || "").localeCompare(b.name || "", "vi"),
    za: (a, b) => (b.name || "").localeCompare(a.name || "", "vi"),
  };
  const compare = comparators[filters.sort] || comparators.newest;
  return result.sort(
    (a, b) =>
      compare(a, b) ||
      String(a.promotion_id).localeCompare(String(b.promotion_id)),
  );
}
