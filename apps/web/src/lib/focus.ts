import { useEffect, useRef } from 'react';

/**
 * Moves keyboard and screen-reader focus to an element (usually a heading with tabIndex={-1})
 * when content is replaced in place, so nobody is left on <body>. Focuses when `key` changes and,
 * with `onMount`, also when the element first appears (a step that replaced a whole form).
 */
export function useFocusOnChange<T extends HTMLElement>(key: unknown, onMount = false) {
  const ref = useRef<T>(null);
  const previous = useRef(key);
  useEffect(() => {
    const changed = !Object.is(previous.current, key);
    previous.current = key;
    if (changed || onMount) ref.current?.focus();
  }, [key, onMount]);
  return ref;
}
