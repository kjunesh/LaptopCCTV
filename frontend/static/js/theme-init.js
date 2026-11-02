/* Apply the saved theme before first paint to avoid a flash. */
(function () {
  try {
    var saved = localStorage.getItem("laptopcctv-theme");
    var theme = saved === "light" || saved === "dark" ? saved : "dark";
    document.documentElement.setAttribute("data-bs-theme", theme);
    document.documentElement.style.colorScheme = theme;
  } catch (error) {
    document.documentElement.setAttribute("data-bs-theme", "dark");
  }
})();
