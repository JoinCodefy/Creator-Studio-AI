const {
  escapeHtml,
  getOAuthConfig,
  getPublicOrigin,
  parseCookies,
  safeEqualStrings,
  sendHtml,
  verifyState,
} = require('../../_lib/googleOAuth');

module.exports = async function handler(req, res) {
  const cfg = getOAuthConfig();
  const { proto, origin } = getPublicOrigin(req);
  const urlObj = new URL(req.url || '/api/oauth/google/callback', origin);
  const errorParam = urlObj.searchParams.get('error');
  const code = urlObj.searchParams.get('code');
  const stateToken = urlObj.searchParams.get('state');

  const clearCookie = [
    'csai_oauth_nonce=',
    'HttpOnly',
    'SameSite=Lax',
    'Path=/api/oauth/google',
    'Max-Age=0',
    ...(proto === 'https' ? ['Secure'] : []),
  ].join('; ');
  res.setHeader('Set-Cookie', clearCookie);

  if (errorParam) {
    return sendHtml(
      res,
      200,
      `<html><body style="background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;">
        <h2>Google Sign-In Cancelled</h2>
        <p>Google returned: <code>${escapeHtml(errorParam)}</code>. You can close this window.</p>
      </body></html>`
    );
  }

  if (!cfg.configured || !code || !stateToken) {
    return sendHtml(
      res,
      400,
      `<html><body style="background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;">
        <h2>Invalid Google OAuth Response</h2>
        <p>Missing authorization code, state, or server configuration.</p>
      </body></html>`
    );
  }

  const parsedState = verifyState(stateToken, cfg.stateSecret);
  const cookies = parseCookies(req);
  if (!parsedState || !safeEqualStrings(cookies.csai_oauth_nonce, parsedState.nonce)) {
    return sendHtml(
      res,
      400,
      `<html><body style="background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;">
        <h2>Security State Verification Failed</h2>
        <p>OAuth state expired or did not match your browser session. Please close this popup and click Continue with Google again.</p>
      </body></html>`
    );
  }

  const targetOrigin = parsedState.origin || origin;
  const redirectUri = `${targetOrigin}/api/oauth/google/callback`;

  try {
    const tokenRes = await fetch('https://oauth2.googleapis.com/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        code,
        client_id: cfg.clientId,
        client_secret: cfg.clientSecret,
        redirect_uri: redirectUri,
        code_verifier: String(parsedState.verifier || ''),
        grant_type: 'authorization_code',
      }).toString(),
    });
    const tokenJson = await tokenRes.json();
    if (!tokenRes.ok || !tokenJson.access_token) {
      const errMsg = tokenJson.error_description || tokenJson.error || `HTTP ${tokenRes.status}`;
      return sendHtml(
        res,
        400,
        `<html><body style="background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;">
          <h2>Token Exchange Failed</h2>
          <p>${escapeHtml(errMsg)}</p>
        </body></html>`
      );
    }

    const expiresIn = Number(tokenJson.expires_in || 3600);
    const expiryIso = new Date(Date.now() + expiresIn * 1000).toISOString();
    const relayPayload = {
      type: 'csai_google_token_relay',
      credentials: {
        token: tokenJson.access_token,
        refresh_token: tokenJson.refresh_token || '',
        expires_in: expiresIn,
        expiry: expiryIso,
        scopes: String(tokenJson.scope || '')
          .split(/\s+/)
          .filter(Boolean),
        relay_refresh_url: `${targetOrigin}/api/oauth/google/refresh`,
      },
    };

    const jsonLiteral = JSON.stringify(relayPayload).replace(/</g, '\\u003c');
    const originLiteral = JSON.stringify(targetOrigin);

    return sendHtml(
      res,
      200,
      `<html><body style="background:#0B0D12;color:#f4f4f5;font-family:system-ui,sans-serif;padding:40px;">
        <div style="max-width:520px;margin:0 auto;border:1px solid rgba(255,255,255,0.12);border-radius:16px;padding:28px;background:#121620;">
          <div style="display:inline-block;padding:4px 10px;border-radius:999px;background:rgba(16,185,129,0.18);color:#6ee7b7;font-size:12px;font-weight:700;">Google Login Verified</div>
          <h2 style="margin:14px 0 8px;">Connecting Your YouTube Channel...</h2>
          <p style="color:#cbd5e1;font-size:14px;">Sending your private channel authorization to Creator Studio AI and closing this window.</p>
        </div>
        <script>
          (function(){
            var payload = ${jsonLiteral};
            var targetOrigin = ${originLiteral};
            try {
              localStorage.setItem('csai_pending_google_relay', JSON.stringify({ credentials: payload.credentials, ts: Date.now() }));
            } catch (e) {}
            try {
              if (window.opener && !window.opener.closed) {
                window.opener.postMessage(payload, targetOrigin);
              }
            } catch (e) {}
            setTimeout(function(){ try { window.close(); } catch (e) {} }, 800);
          })();
        </script>
      </body></html>`
    );
  } catch (err) {
    return sendHtml(
      res,
      500,
      `<html><body style="background:#0B0D12;color:#fca5a5;font-family:system-ui,sans-serif;padding:40px;">
        <h2>OAuth Callback Error</h2>
        <p>${escapeHtml(err && err.message ? err.message : String(err))}</p>
      </body></html>`
    );
  }
};
