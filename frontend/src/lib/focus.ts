/** Elements a modal dialog can focus with Tab, in document order, before the disabled ones are filtered out. */
export const FOCUSABLE = 'a[href], button, input, textarea, select, [tabindex]:not([tabindex="-1"])';

/**
 * Where Tab should move focus inside a modal dialog (WAI-ARIA dialog pattern).
 * `items` are the dialog's enabled focusable elements. Returns the next one, wrapping
 * at both ends, or "dialog" when none is enabled (focus then stays on the dialog
 * itself). The dialog moves focus itself on every Tab rather than letting the browser
 * do it, because Safari and WebKit skip buttons by default and would leave the dialog.
 */
export function trappedFocus<T>(items: readonly T[], active: T | null, backwards: boolean): T | "dialog" {
  if (items.length === 0) return "dialog";
  const index = active === null ? -1 : items.indexOf(active);
  // Focus outside the dialog, or on the dialog itself, comes back to one end.
  if (index === -1) return backwards ? items[items.length - 1] : items[0];
  return items[(index + (backwards ? -1 : 1) + items.length) % items.length];
}
