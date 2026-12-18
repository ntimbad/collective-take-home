// Tiny client-side routing: pushState plus a popstate event so App re-renders.
export function navigate(href: string) {
  window.history.pushState(null, "", href);
  window.dispatchEvent(new PopStateEvent("popstate"));
}
