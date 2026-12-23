// Sets the theme before first paint, so a dark-mode reader never sees a white
// flash. Loaded as a file, not inline, so the page needs no inline scripts.
(function () {
  var saved = null;
  try {
    saved = JSON.parse(localStorage.getItem("agentarxiv.theme") || "null");
  } catch (e) {}
  var choice = saved && saved.state && saved.state.theme;
  var dark = choice ? choice === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
})();
