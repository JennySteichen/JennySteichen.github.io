// The "Print or save as PDF" button. In its own file because the server's content policy
// (deploy/nginx-family-recipes.conf) doesn't allow scripts written inside a page.
for (const button of document.querySelectorAll("[data-print]")) {
  button.addEventListener("click", () => window.print());
}
