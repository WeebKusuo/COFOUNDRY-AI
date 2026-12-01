// The application is dark-only (design/redesign/REDESIGN_AUDIT.md §0, decision 5). Set the theme
// before React renders, so there is no flash of another palette.
(function () {
  document.documentElement.setAttribute('data-theme', 'dark');
})();
