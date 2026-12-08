// CSSOM replacement for react-style-singleton (Vite alias, RADIX_SHIM=1).
// react-remove-scroll-bar asks it to inject a <style> with `body { overflow: hidden }`
// and scrollbar-gap rules. Under `style-src 'self'` that element is blocked, so
// instead we toggle a class on <html>; the rule lives in the static CSS
// (shared/base.css: `html.rs-scroll-locked body { overflow: hidden; }`).
// The CSS text passed in is ignored on purpose.
import { useEffect } from 'react';

const CLASS = 'rs-scroll-locked';
let users = 0;

export const stylesheetSingleton = () => {
  // Same counting as the original: first add applies, last remove clears.
  let counter = 0;
  return {
    add: (_css: string) => {
      if (counter++ === 0 && users++ === 0) document.documentElement.classList.add(CLASS);
    },
    remove: () => {
      if (--counter === 0 && --users === 0) document.documentElement.classList.remove(CLASS);
    },
  };
};

export const styleHookSingleton = () => {
  const sheet = stylesheetSingleton();
  return (styles: string, isDynamic?: boolean) => {
    useEffect(() => {
      sheet.add(styles);
      return () => sheet.remove();
    }, [styles && isDynamic]);
  };
};

export const styleSingleton = () => {
  const useStyle = styleHookSingleton();
  const Sheet = ({ styles, dynamic }: { styles: string; dynamic?: boolean }) => {
    useStyle(styles, dynamic);
    return null;
  };
  return Sheet;
};
