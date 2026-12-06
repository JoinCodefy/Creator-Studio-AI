const crypto = require('crypto');
const {
  YOUTUBE_SCOPES,
  createCodeChallenge,
  createCodeVerifier,
  escapeHtml,
  getOAuthConfig,
  getPublicOrigin,
  sendHtml,
  sendJson,
  signState,
} = require('../../_lib/googleOAuth');

module.exports = async function handler(req, res) {
  const cfg = getOAuthConfig();
  const { proto, origin } = getPublicOrigin(req);
  const urlObj = new URL(req.url || '/api/oauth/google/start', origin);
  const asJson = urlObj.searchParams.get('format') === 'json';

  if (!cfg.configured) {
    if (asJson) {
      return sendJson(res, 400, {
        detail: 'Vercel GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are not configured yet.',
      });
    }
    return sendHtml(
      res,
      400,
      `<html><body style="background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;">
        <div style="max-width:560px;margin:0 auto;border:1px solid rgba(255,255,255,0.12);border-radius:16px;padding:28px;background:#121620;">
          <h2>1-Click Google Sign-In Not Configured Yet</h2>
          <p style="color:#cbd5e1;font-size:14px;">Set <code>GOOGLE_CLIENT_ID</code> and <code>GOOGLE_CLIENT_SECRET</code> in Vercel Project Environment Variables with Redirect URI:<br/><code>${escapeHtml(origin)}/api/oauth/google/callback</code></p>
        </div>
      </body></html>`
    );
  }

  const nonce = crypto.randomBytes(16).toString('hex');
  const verifier = createCodeVerifier();
  const challenge = createCodeChallenge(verifier);
  const redirectUri = `${origin}/api/oauth/google/callback`;
  const state = signState(
    {
      nonce,
      verifier,
      origin,
      iat: Date.now(),
    },
    cfg.stateSecret
  );

  const authParams = new URLSearchParams({
    client_id: cfg.clientId,
    redirect_uri: redirectUri,
    response_type: 'code',
    scope: YOUTUBE_SCOPES,
    access_type: 'offline',
    include_granted_scopes: 'true',
    prompt: 'select_account consent',
    code_challenge: challenge,
    code_challenge_method: 'S256',
    state,
  });

  const loginHint = (urlObj.searchParams.get('login_hint') || '').trim();
  if (loginHint) authParams.set('login_hint', loginHint);

  const cookieFlags = [
    `csai_oauth_nonce=${encodeURIComponent(nonce)}`,
    'HttpOnly',
    'SameSite=Lax',
    'Path=/api/oauth/google',
    'Max-Age=900',
  ];
  if (proto === 'https') cookieFlags.push('Secure');
  res.setHeader('Set-Cookie', cookieFlags.join('; '));

  const authUrl = `https://accounts.google.com/o/oauth2/v2/auth?${authParams.toString()}`;
  if (asJson) {
    return sendJson(res, 200, { auth_url: authUrl, redirect_uri: redirectUri, mode: 'vercel_relay' });
  }

  res.statusCode = 302;
  res.setHeader('Location', authUrl);
  res.setHeader('Cache-Control', 'no-store');
  res.end();
};
