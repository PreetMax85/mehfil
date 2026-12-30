let scrollRequestId = 0;

function waitForWindowScrollTop(): Promise<void> {
  if (typeof window === 'undefined' || typeof window.scrollTo !== 'function') {
    return Promise.resolve();
  }

  const currentY = window.scrollY ?? window.pageYOffset ?? 0;
  if (currentY <= 0) {
    return Promise.resolve();
  }

  let result: unknown;
  try {
    result = window.scrollTo({ top: 0, behavior: 'smooth' });
  } catch {
    try {
      window.scrollTo(0, 0);
    } catch {
      // Ignore in non-scrolling test environments (e.g., jsdom)
    }
    return Promise.resolve();
  }

  // Modern Web Guidance: await native scroll method promise when supported (Chrome 150+)
  if (result instanceof Promise) {
    return result;
  }

  // Faithful fallback for browsers where scrollTo() returns undefined
  return new Promise((resolve) => {
    let timeoutId: ReturnType<typeof setTimeout> | undefined;

    const finish = () => {
      if (timeoutId) clearTimeout(timeoutId);
      window.removeEventListener('scrollend', finish);
      window.removeEventListener('scroll', onScroll);
      resolve();
    };

    const onScroll = () => {
      if (timeoutId) clearTimeout(timeoutId);
      timeoutId = setTimeout(finish, 100);
    };

    window.addEventListener('scrollend', finish, { once: true });
    window.addEventListener('scroll', onScroll, { passive: true });
    timeoutId = setTimeout(finish, 100);
  });
}

export async function scrollToTopAndFocus(target: HTMLElement | null): Promise<void> {
  if (!target) return;
  const reqId = ++scrollRequestId;

  // Focus synchronously inside the tap gesture so Android/iOS open the virtual keyboard reliably
  target.focus({ preventScroll: true });
  if (target instanceof HTMLInputElement && target.value.length > 0) {
    target.select();
  }

  await waitForWindowScrollTop();

  // Suppress re-focus if a newer scroll-to-focus request superseded this one
  if (reqId !== scrollRequestId) return;
}
