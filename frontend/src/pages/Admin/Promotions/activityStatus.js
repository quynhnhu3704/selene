// Manual activity is separate from the date/usage lifecycle.
export const ACTIVITY_STATUSES = [
  { key: "active", label: "Hoạt động" },
  { key: "inactive", label: "Đã khóa" },
];

export const getActivityStatus = (status) =>
  ["inactive", "locked", "paused"].includes(status) ? "inactive" : "active";
