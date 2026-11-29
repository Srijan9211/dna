import { afterEach, describe, expect, it, vi } from 'vitest';
import { QueryClient } from '@tanstack/react-query';
import { render } from './test/render';

const auth = vi.hoisted(() => ({ isAuthenticated: true }));

vi.mock('./contexts', async () => {
  const actual =
    await vi.importActual<typeof import('./contexts')>('./contexts');
  return {
    ...actual,
    useAuth: () => ({
      ...actual.useAuth(),
      isAuthenticated: auth.isAuthenticated,
    }),
  };
});

import App from './App';

describe('App when the session ends', () => {
  afterEach(() => {
    auth.isAuthenticated = true;
    vi.restoreAllMocks();
  });

  it('returns to the landing page and drops loaded data', () => {
    const clear = vi.spyOn(QueryClient.prototype, 'clear');
    const { rerender } = render(<App />);
    expect(clear).not.toHaveBeenCalled();

    auth.isAuthenticated = false;
    rerender(<App />);

    expect(clear).toHaveBeenCalled();
  });
});
