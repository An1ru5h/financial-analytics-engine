import { decodeJwt, completeLogin, CALLBACK_PATH } from './oidc';

function fakeJwt(claims) {
  const enc = (o) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `${enc({ alg: 'RS256' })}.${enc(claims)}.sig`;
}

test('decodes the claims of a token', () => {
  expect(decodeJwt(fakeJwt({ sub: 'u1', name: 'Priya' }))).toEqual({ sub: 'u1', name: 'Priya' });
  expect(decodeJwt('not-a-token')).toBeNull();
});

test('a callback whose state does not match is refused and the code is cleared from the URL', async () => {
  window.history.pushState(null, '', `${CALLBACK_PATH}?code=abc&state=forged`);
  sessionStorage.setItem('sidwell.oidc.pending', JSON.stringify({ state: 'real', verifier: 'v', nonce: 'n', returnTo: '/' }));
  const r = await completeLogin();
  expect(r).toEqual({ attempted: true, success: false, error: 'Sign-in could not be verified. Please try again.' });
  expect(window.location.pathname).toBe('/');
  expect(window.location.search).toBe('');
});

test('pages other than the callback are left alone', async () => {
  window.history.pushState(null, '', '/consolidation');
  expect(await completeLogin()).toEqual({ attempted: false, success: false, error: null });
});
