// The page is complete without this file: it only adds movement, and none for who asked for less.
const still = matchMedia("(prefers-reduced-motion: reduce)").matches;

if (!still) {
  const sky = document.querySelector("[data-sky]");
  addEventListener("pointermove", (event) => sky?.style.setProperty("--x", (event.clientX / innerWidth).toFixed(3)), {
    passive: true,
  });

  const seen = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add("seen");
      seen.unobserve(entry.target);
    }
  });
  for (const item of document.querySelectorAll(".features li, .cards article")) {
    item.classList.add("reveal");
    seen.observe(item);
  }
}
