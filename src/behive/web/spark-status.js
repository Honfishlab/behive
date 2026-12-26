/* Independent inference status. No model requests originate from the browser. */
(async function () {
  const badge = document.getElementById("sparkInferenceStatus");
  if (!badge) return;
  async function refresh() {
    try {
      const response = await fetch("/health/llm", {cache: "no-store"});
      if (!response.ok) throw new Error("status unavailable");
      const info = await response.json();
      badge.textContent = info.mode === "cloud" ? "Cloud: explicitly enabled" :
        (info.ready ? "Spark: ready" : "Spark: offline");
      badge.title = info.detail + " | " + info.model;
      badge.style.color = info.mode === "cloud" ? "#d99738" : (info.ready ? "#39b87a" : "#ee7777");
    } catch (_) {
      badge.textContent = "Spark: status unavailable";
      badge.style.color = "#ee7777";
      badge.title = "Unable to verify inference readiness";
    }
  }
  await refresh();
  setInterval(refresh, 30000);
})();
